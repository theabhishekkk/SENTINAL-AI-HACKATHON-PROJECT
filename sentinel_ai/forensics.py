from __future__ import annotations

import io
from pathlib import Path
from typing import Dict, Optional

import cv2
import numpy as np
from PIL import Image

from .config import EngineConfig
from .schemas import DiagnosticsReport, FaceDetectionReport


def _save_png(img: Image.Image, target: Path) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    img.save(target, format="PNG")
    return str(target)


def compute_ela(working_rgb: Image.Image, quality: int = 90, scale: float = 15.0) -> tuple[np.ndarray, Image.Image]:
    """Computes Error Level Analysis raw error map (float32) and scaled visual RGB image."""
    buf = io.BytesIO()
    working_rgb.save(buf, format="JPEG", quality=quality)
    buf.seek(0)
    recompressed = Image.open(buf).convert("RGB")

    orig_arr = np.asarray(working_rgb, dtype=np.float32)
    recomp_arr = np.asarray(recompressed, dtype=np.float32)
    diff = np.abs(orig_arr - recomp_arr)  # shape (H, W, 3)

    raw_map = diff.mean(axis=2)
    vis_arr = np.clip(diff * scale, 0, 255).astype(np.uint8)
    return raw_map, Image.fromarray(vis_arr, mode="RGB")


def compute_fft_visual(working_rgb: Image.Image) -> Image.Image:
    """Computes 2D-FFT log-magnitude spectrum for visual inspection only."""
    gray = cv2.cvtColor(np.asarray(working_rgb), cv2.COLOR_RGB2GRAY).astype(np.float32)
    f_shift = np.fft.fftshift(np.fft.fft2(gray))
    mag = np.log1p(np.abs(f_shift))
    mag_norm = cv2.normalize(mag, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    colored = cv2.applyColorMap(mag_norm, cv2.COLORMAP_INFERNO)
    return Image.fromarray(cv2.cvtColor(colored, cv2.COLOR_BGR2RGB), mode="RGB")


def compute_blur_residual(working_rgb: Image.Image) -> tuple[float, Image.Image]:
    """
    Computes high-pass blur/noise residual map (replaces unverified PRNU wording).
    Highlights smoothing/sharpening boundaries independently of AI classifiers.
    """
    rgb_np = np.asarray(working_rgb, dtype=np.float32)
    blurred = cv2.GaussianBlur(rgb_np, (5, 5), 0)
    residual = np.abs(rgb_np - blurred)
    residual_std = float(residual.std())
    vis = cv2.normalize(residual.mean(axis=2), None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    colored = cv2.applyColorMap(vis, cv2.COLORMAP_VIRIDIS)
    return residual_std, Image.fromarray(cv2.cvtColor(colored, cv2.COLOR_BGR2RGB), mode="RGB")


def run_forensic_diagnostics(
    working_rgb: Image.Image,
    face_report: FaceDetectionReport,
    face_crop: Optional[Image.Image],
    config: EngineConfig,
    artifact_dir: Optional[str | Path] = None,
) -> DiagnosticsReport:
    # Cap diagnostic working copy so 16MP+ images don't stall CPU FFT/PNG generation
    h0, w0 = working_rgb.height, working_rgb.width
    max_side = max(h0, w0)
    if max_side > config.max_diagnostic_side:
        scale_f = config.max_diagnostic_side / float(max_side)
        diag_rgb = working_rgb.resize(
            (int(w0 * scale_f), int(h0 * scale_f)), Image.Resampling.LANCZOS
        )
        scaled_bbox = (
            [int(v * scale_f) for v in face_report.selected_bbox]
            if face_report.selected_bbox is not None
            else None
        )
    else:
        diag_rgb = working_rgb
        scaled_bbox = face_report.selected_bbox

    raw_ela, ela_vis = compute_ela(diag_rgb, quality=config.ela_quality, scale=config.ela_scale)
    fft_vis = compute_fft_visual(diag_rgb)
    blur_std, blur_vis = compute_blur_residual(diag_rgb)

    h, w = raw_ela.shape
    total_pixels = h * w
    notes: list[str] = [
        "2D-FFT spectrum is provided for visual support only and does not directly alter the automated score."
    ]

    ela_available = False
    ela_face_mean: Optional[float] = None
    ela_bg_mean: Optional[float] = None
    ela_ratio: Optional[float] = None
    diagnostic_score: Optional[float] = None

    if face_report.suitable_face_detected and scaled_bbox is not None:
        x, y, bw, bh = scaled_bbox
        face_mask = np.zeros((h, w), dtype=bool)
        face_mask[y : y + bh, x : x + bw] = True
        bg_mask = ~face_mask

        face_px = int(face_mask.sum())
        bg_px = int(bg_mask.sum())
        bg_ratio = bg_px / float(total_pixels)

        if face_px >= config.min_face_pixels and bg_px >= config.min_bg_pixels and bg_ratio >= config.min_bg_ratio:
            ela_face_mean = round(float(raw_ela[face_mask].mean()), 4)
            ela_bg_mean = round(float(raw_ela[bg_mask].mean()), 4)
            denom = max(ela_bg_mean, 0.25)
            ela_ratio = round(ela_face_mean / denom, 3)
            diagnostic_score = round(float(np.clip((ela_ratio - 1.0) / 1.5, 0.0, 1.0)), 4)
            ela_available = True
            notes.append(
                f"Regional ELA face-to-background ratio is {ela_ratio:.2f} "
                f"(face={ela_face_mean:.2f}, background={ela_bg_mean:.2f})."
            )
        else:
            notes.append(
                "Regional ELA mismatch marked Unavailable: insufficient face or background sample area."
            )
    else:
        notes.append(
            "Regional ELA face-vs-background comparison marked Unavailable because no suitable face was detected."
        )

    artifacts: Dict[str, Optional[str]] = {
        "original": None,
        "face_crop": None,
        "ela": None,
        "fft": None,
        "blur_residual": None,
    }
    if artifact_dir is not None:
        out = Path(artifact_dir)
        artifacts["original"] = _save_png(diag_rgb, out / "original_preview.png")
        artifacts["ela"] = _save_png(ela_vis, out / "ela.png")
        artifacts["fft"] = _save_png(fft_vis, out / "fft.png")
        artifacts["blur_residual"] = _save_png(blur_vis, out / "blur_residual.png")
        if face_crop is not None:
            artifacts["face_crop"] = _save_png(face_crop, out / "face_crop.png")

    return DiagnosticsReport(
        ela_available=ela_available,
        ela_face_mean=ela_face_mean,
        ela_bg_mean=ela_bg_mean,
        ela_face_bg_ratio=ela_ratio,
        diagnostic_score=diagnostic_score,
        blur_residual_std=round(blur_std, 3),
        notes=notes,
        artifacts=artifacts,
    )
