from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageOps

from .config import EngineConfig
from .schemas import FaceDetectionReport, QualityReport

FACE_SEARCH_SIDE = 1280
MAX_WORKING_PIXELS = 24_000_000


def prepare_working_copy(original_img: Image.Image) -> Tuple[Image.Image, bool]:
    """Applies EXIF orientation transpose ONLY to an in-memory RGB working copy."""
    orig_size = original_img.size
    exif = original_img.getexif()
    orientation = exif.get(274, 1) if exif else 1
    transposed = ImageOps.exif_transpose(original_img)
    if transposed.has_transparency_data:
        # Hidden colours under transparent pixels must not reach the models. Flatten on white.
        rgba = transposed.convert("RGBA")
        transposed = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
    corrected = (orientation != 1) or (transposed.size != orig_size)
    working = transposed.convert("RGB")
    if working.width * working.height > MAX_WORKING_PIXELS:       # saves memory; the original stays as it is
        scale = (MAX_WORKING_PIXELS / (working.width * working.height)) ** 0.5
        working = working.resize((int(working.width * scale), int(working.height * scale)), Image.Resampling.LANCZOS)
    return working, corrected


def _detect_faces_yunet(rgb_np: np.ndarray, onnx_path: Path) -> List[Tuple[int, int, int, int]]:
    h, w = rgb_np.shape[:2]
    bgr = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2BGR)
    detector = cv2.FaceDetectorYN.create(
        str(onnx_path), "", (w, h), score_threshold=0.65, nms_threshold=0.3, top_k=20
    )
    _, faces = detector.detect(bgr)
    boxes: List[Tuple[int, int, int, int]] = []
    if faces is not None:
        for row in faces:
            x, y, bw, bh = int(row[0]), int(row[1]), int(row[2]), int(row[3])
            x = max(0, x)
            y = max(0, y)
            bw = min(bw, w - x)
            bh = min(bh, h - y)
            if bw > 0 and bh > 0:
                boxes.append((x, y, bw, bh))
    return boxes


def _detect_faces_haar(rgb_np: np.ndarray) -> List[Tuple[int, int, int, int]]:
    if not hasattr(cv2, "CascadeClassifier") or not hasattr(cv2, "data"):
        return []
    cascade_path = Path(getattr(cv2.data, "haarcascades", "")) / "haarcascade_frontalface_default.xml"
    if not cascade_path.is_file():
        return []
    gray = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2GRAY)
    gray = cv2.equalizeHist(gray)
    cascade = cv2.CascadeClassifier(str(cascade_path))
    if cascade.empty():
        return []
    raw_boxes = cascade.detectMultiScale(
        gray, scaleFactor=1.1, minNeighbors=5, minSize=(32, 32)
    )
    return [(int(x), int(y), int(w), int(h)) for (x, y, w, h) in raw_boxes]


def find_faces(working_rgb: Image.Image, config: EngineConfig) -> Tuple[List[Tuple[int, int, int, int]], str]:
    """Every face found, largest first, with the detector's name."""
    small = working_rgb.copy()
    small.thumbnail((FACE_SEARCH_SIDE, FACE_SEARCH_SIDE))     # faster, and YuNet is steadier on moderate sizes
    scale = working_rgb.width / small.width
    rgb_np = np.array(small)
    yunet_path = Path(config.yunet_onnx_path) if config.yunet_onnx_path else None
    if yunet_path and yunet_path.exists():
        boxes, name = _detect_faces_yunet(rgb_np, yunet_path), "opencv_yunet"
    else:
        boxes, name = _detect_faces_haar(rgb_np), "opencv_haar_offline"
    boxes = [tuple(round(v * scale) for v in box) for box in boxes]
    return sorted(boxes, key=lambda b: b[2] * b[3], reverse=True), name


def crop_face(working_rgb: Image.Image, box: Tuple[int, int, int, int]) -> Image.Image:
    """A square around the face with a 30% margin, so the face keeps its shape when the model resizes it."""
    x, y, bw, bh = box
    half, cx, cy = max(bw, bh) * 0.80, x + bw / 2, y + bh / 2
    return working_rgb.crop((max(0, round(cx - half)), max(0, round(cy - half)),
                             min(working_rgb.width, round(cx + half)), min(working_rgb.height, round(cy + half))))


def detect_face(working_rgb: Image.Image, config: EngineConfig) -> Tuple[FaceDetectionReport, List[Image.Image]]:
    """Every suitable face, largest first. Never substitutes a centre crop when there is none."""
    boxes, detector = find_faces(working_rgb, config)
    usable = [b for b in boxes if min(b[2:]) >= config.min_face_size_px]
    checked = usable[: config.max_faces]
    if not boxes:
        note = "No face detected. The face check was skipped; no center crop substituted."
    elif not usable:
        note = (f"Detected face ({boxes[0][2]}x{boxes[0][3]}px) is smaller than the minimum "
                f"{config.min_face_size_px}px needed for the face check.")
    else:
        note = f"{len(boxes)} face(s) found, {len(checked)} checked."
        if len(boxes) > len(checked):
            note += f" Not checked, too small or too many: {len(boxes) - len(checked)}."
    first = (checked or boxes or [None])[0]
    report = FaceDetectionReport(
        detector_used=detector, face_detected=bool(boxes), suitable_face_detected=bool(usable), face_count=len(boxes),
        selected_bbox=list(first) if first else None,
        face_area_ratio=round(first[2] * first[3] / float(working_rgb.width * working_rgb.height), 4) if first else None,
        multiple_faces=len(boxes) > 1, note=note, checked_boxes=[list(b) for b in checked])
    return report, [crop_face(working_rgb, b) for b in checked]


def assess_image_quality(
    original_img: Image.Image,
    working_rgb: Image.Image,
    orientation_corrected: bool,
    file_size_bytes: int,
    config: EngineConfig,
) -> Tuple[QualityReport, List[Image.Image]]:
    rgb_np = np.array(working_rgb)
    h, w = rgb_np.shape[:2]
    gray = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2HSV)

    blur_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness = float(hsv[:, :, 2].mean())
    contrast = float(gray.std())
    bpp = (file_size_bytes * 8.0) / float(original_img.width * original_img.height)

    # Check JPEG quantization tables if JPEG
    quant_indicator: Optional[str] = None
    q_tables = getattr(original_img, "quantization", None)
    if q_tables:
        first_table = next(iter(q_tables.values()))
        avg_q = float(np.mean(first_table))
        if avg_q >= 45.0:
            quant_indicator = f"heavy_jpeg_compression (mean_q={avg_q:.1f})"
        elif avg_q >= 20.0:
            quant_indicator = f"moderate_jpeg_compression (mean_q={avg_q:.1f})"
        else:
            quant_indicator = f"light_jpeg_compression (mean_q={avg_q:.1f})"

    face_report, face_crops = detect_face(working_rgb, config)

    limitations: List[str] = []
    if blur_var < config.blur_laplacian_low:
        limitations.append(f"Image is blurry (Laplacian variance={blur_var:.1f} < {config.blur_laplacian_low}).")
    if brightness < config.brightness_low:
        limitations.append(f"Low-light exposure (mean brightness={brightness:.1f}/255).")
    elif brightness > config.brightness_high:
        limitations.append(f"Overexposed image (mean brightness={brightness:.1f}/255).")
    if contrast < config.contrast_low:
        limitations.append(f"Very low contrast (std={contrast:.1f}).")
    # The JPEG tables say how hard the file was compressed. Bits per pixel also depends on the scene (a plain wall needs
    # few), so alone it is only a note.
    heavily_compressed = bool(quant_indicator and quant_indicator.startswith("heavy_"))
    if heavily_compressed:
        limitations.insert(
            0,
            f"Heavy recompression suspected (bpp={bpp:.2f}, {quant_indicator}); "
            "compression artifacts can distort every check.",
        )
    elif bpp < config.recompression_bpp_low:
        limitations.append(f"Few bits per pixel ({bpp:.2f}). The photo may have been forwarded or resaved.")
    if not face_report.suitable_face_detected:
        limitations.append(face_report.note)
    elif face_report.multiple_faces:
        limitations.append(face_report.note)

    # Too poor to judge at all
    severe_quality_issue = (
        blur_var < (config.blur_laplacian_low * 0.5)
        or brightness < (config.brightness_low * 0.7)
        or contrast < (config.contrast_low * 0.6)
    )
    # A missing face limits the face check only. It no longer blocks the other checks.
    suitable_for_decisive = not severe_quality_issue and not (heavily_compressed and config.heavy_compression_inconclusive)

    report = QualityReport(
        width=w,
        height=h,
        orientation_corrected=orientation_corrected,
        blur_laplacian=round(blur_var, 2),
        brightness_mean=round(brightness, 2),
        contrast_std=round(contrast, 2),
        bits_per_pixel=round(bpp, 3),
        jpeg_quant_indicator=quant_indicator,
        suitable_for_decisive=suitable_for_decisive,
        heavily_compressed=heavily_compressed,
        limitations=limitations,
        face=face_report,
    )
    return report, face_crops
