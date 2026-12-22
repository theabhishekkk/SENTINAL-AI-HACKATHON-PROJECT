from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageOps

from .config import EngineConfig
from .schemas import FaceDetectionReport, QualityReport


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
    return transposed.convert("RGB"), corrected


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
    rgb_np = np.array(working_rgb)
    yunet_path = Path(config.yunet_onnx_path) if config.yunet_onnx_path else None
    if yunet_path and yunet_path.exists():
        boxes, name = _detect_faces_yunet(rgb_np, yunet_path), "opencv_yunet"
    else:
        boxes, name = _detect_faces_haar(rgb_np), "opencv_haar_offline"
    return sorted(boxes, key=lambda b: b[2] * b[3], reverse=True), name


def crop_face(working_rgb: Image.Image, box: Tuple[int, int, int, int]) -> Image.Image:
    """The face with a 15% margin on each side."""
    x, y, bw, bh = box
    pad_x, pad_y = int(bw * 0.15), int(bh * 0.15)
    return working_rgb.crop((max(0, x - pad_x), max(0, y - pad_y),
                             min(working_rgb.width, x + bw + pad_x), min(working_rgb.height, y + bh + pad_y)))


def detect_face(
    working_rgb: Image.Image,
    config: EngineConfig,
) -> Tuple[FaceDetectionReport, Optional[Image.Image]]:
    """
    Detects faces on the working copy.
    CRITICAL: Never returns a center crop when no suitable face is found.
    """
    total_area = float(working_rgb.width * working_rgb.height)
    boxes, detector_name = find_faces(working_rgb, config)

    if not boxes:
        return (
            FaceDetectionReport(
                detector_used=detector_name,
                face_detected=False,
                suitable_face_detected=False,
                face_count=0,
                selected_bbox=None,
                face_area_ratio=None,
                multiple_faces=False,
                note="No face detected. Face-based checks skipped; no center crop substituted.",
            ),
            None,
        )

    x, y, bw, bh = boxes[0]
    area_ratio = round((bw * bh) / total_area, 4)
    multiple = len(boxes) > 1

    if bw < config.min_face_size_px or bh < config.min_face_size_px:
        return (
            FaceDetectionReport(
                detector_used=detector_name,
                face_detected=True,
                suitable_face_detected=False,
                face_count=len(boxes),
                selected_bbox=[x, y, bw, bh],
                face_area_ratio=area_ratio,
                multiple_faces=multiple,
                note=(
                    f"Detected face ({bw}x{bh}px) is smaller than the minimum "
                    f"{config.min_face_size_px}px needed for reliable face-region analysis."
                ),
            ),
            None,
        )

    face_crop = crop_face(working_rgb, boxes[0])

    note = f"Selected largest face ({bw}x{bh}px)."
    if multiple:
        note = (
            f"Multiple faces detected ({len(boxes)}). Analysing largest face ({bw}x{bh}px); "
            "secondary faces were not individually cropped."
        )

    return (
        FaceDetectionReport(
            detector_used=detector_name,
            face_detected=True,
            suitable_face_detected=True,
            face_count=len(boxes),
            selected_bbox=[x, y, bw, bh],
            face_area_ratio=area_ratio,
            multiple_faces=multiple,
            note=note,
        ),
        face_crop,
    )


def assess_image_quality(
    original_img: Image.Image,
    working_rgb: Image.Image,
    orientation_corrected: bool,
    file_size_bytes: int,
    config: EngineConfig,
) -> Tuple[QualityReport, Optional[Image.Image]]:
    rgb_np = np.array(working_rgb)
    h, w = rgb_np.shape[:2]
    gray = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2HSV)

    blur_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness = float(hsv[:, :, 2].mean())
    contrast = float(gray.std())
    bpp = (file_size_bytes * 8.0) / float(w * h)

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

    face_report, face_crop = detect_face(working_rgb, config)

    limitations: List[str] = []
    if blur_var < config.blur_laplacian_low:
        limitations.append(f"Image is blurry (Laplacian variance={blur_var:.1f} < {config.blur_laplacian_low}).")
    if brightness < config.brightness_low:
        limitations.append(f"Low-light exposure (mean brightness={brightness:.1f}/255).")
    elif brightness > config.brightness_high:
        limitations.append(f"Overexposed image (mean brightness={brightness:.1f}/255).")
    if contrast < config.contrast_low:
        limitations.append(f"Very low contrast (std={contrast:.1f}).")
    heavily_compressed = bpp < config.recompression_bpp_low or bool(
        quant_indicator and quant_indicator.startswith("heavy_")
    )
    if heavily_compressed:
        limitations.insert(
            0,
            f"Heavy recompression suspected (bpp={bpp:.2f}, {quant_indicator or 'non-JPEG'}); "
            "compression artifacts can distort AI and ELA signals.",
        )
    if not face_report.suitable_face_detected:
        limitations.append(face_report.note)
    elif face_report.multiple_faces:
        limitations.append(face_report.note)

    # Suitability gate (M07 & M10)
    severe_quality_issue = (
        blur_var < (config.blur_laplacian_low * 0.5)
        or brightness < (config.brightness_low * 0.7)
        or contrast < (config.contrast_low * 0.6)
    )
    face_ok = face_report.suitable_face_detected or (not config.require_face_for_decisive)
    compression_ok = not (heavily_compressed and config.heavy_compression_inconclusive)
    suitable_for_decisive = (not severe_quality_issue) and face_ok and compression_ok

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
        limitations=limitations,
        face=face_report,
    )
    return report, face_crop
