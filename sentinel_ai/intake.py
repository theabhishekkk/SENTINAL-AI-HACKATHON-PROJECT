from __future__ import annotations

import hashlib
import io
from pathlib import Path
from typing import Any, Dict, Tuple

from PIL import ExifTags, Image, UnidentifiedImageError

from .config import EngineConfig
from .schemas import ExifReport, IntakeValidation

EXIF_IFD = 34665  # Capture times and lens details sit in this nested block

SAFE_EXIF_KEYS = {
    "Make", "Model", "Software", "DateTime", "DateTimeOriginal",
    "DateTimeDigitized", "Orientation", "ExifImageWidth", "ExifImageHeight",
    "ColorSpace", "LensModel",
}


def compute_sha256_bytes(raw_bytes: bytes) -> str:
    return hashlib.sha256(raw_bytes).hexdigest()


def validate_and_load_original(
    source: str | Path | bytes,
    config: EngineConfig,
) -> Tuple[IntakeValidation, bytes | None, Image.Image | None]:
    """
    Validates raw bytes BEFORE any working-copy transform.
    Returns (IntakeValidation, raw_bytes, loaded_pil_image_or_None).
    """
    if isinstance(source, bytes):
        raw_bytes = source
    else:
        path = Path(source)
        if not path.is_file():
            return (
                IntakeValidation(
                    valid=False,
                    sha256=None,
                    file_size_bytes=0,
                    errors=["File does not exist or is not a regular file."],
                ),
                None,
                None,
            )
        raw_bytes = path.read_bytes()

    file_size = len(raw_bytes)
    if file_size == 0:
        return (
            IntakeValidation(
                valid=False,
                sha256=compute_sha256_bytes(raw_bytes),
                file_size_bytes=0,
                errors=["File is empty (0 bytes)."],
            ),
            raw_bytes,
            None,
        )

    sha256_hex = compute_sha256_bytes(raw_bytes)
    errors: list[str] = []

    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            detected_fmt = (probe.format or "").upper()
            n_frames = int(getattr(probe, "n_frames", 1))
            is_animated = bool(getattr(probe, "is_animated", False))
            width, height = probe.size
            megapixels = (width * height) / 1_000_000.0
            if megapixels > config.max_megapixels:
                raise Image.DecompressionBombError  # Reject before decoding the pixels
            q_tables = getattr(probe, "quantization", None)
            # Full decode forces corruption detection (truncated streams, bad headers)
            probe.load()
            img_copy = probe.copy()
            if q_tables:
                img_copy.quantization = q_tables
    except Image.DecompressionBombError:
        return (
            IntakeValidation(
                valid=False,
                sha256=sha256_hex,
                file_size_bytes=file_size,
                errors=[f"Image resolution exceeds the {config.max_megapixels:.0f} MP limit."],
            ),
            raw_bytes,
            None,
        )
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        errors.append(f"File is corrupted or not a readable image ({exc.__class__.__name__}).")
        return (
            IntakeValidation(
                valid=False,
                sha256=sha256_hex,
                file_size_bytes=file_size,
                errors=errors,
            ),
            raw_bytes,
            None,
        )

    if file_size > config.max_file_size_bytes:
        mb = file_size / (1024 * 1024)
        max_mb = config.max_file_size_bytes / (1024 * 1024)
        errors.append(f"File size {mb:.2f} MB exceeds the {max_mb:.0f} MB limit.")

    if detected_fmt not in config.allowed_formats:
        allowed = ", ".join(config.allowed_formats)
        errors.append(f"Unsupported format '{detected_fmt or 'UNKNOWN'}'. Allowed: {allowed}.")

    if n_frames > config.max_frames or is_animated:
        errors.append(f"Multi-frame or animated image ({n_frames} frames) is not supported; single frame required.")

    if width < config.min_width or height < config.min_height:
        errors.append(
            f"Image dimensions ({width}x{height}) are below minimum {config.min_width}x{config.min_height}px."
        )

    validation = IntakeValidation(
        valid=(len(errors) == 0),
        sha256=sha256_hex,
        file_size_bytes=file_size,
        detected_format=detected_fmt,
        width=width,
        height=height,
        megapixels=round(megapixels, 3),
        frame_count=n_frames,
        errors=errors,
    )
    return validation, raw_bytes, (img_copy if validation.valid else None)


def extract_exif_from_bytes(raw_bytes: bytes) -> ExifReport:
    """
    Reads structured EXIF from original bytes only.
    Distinguishes PRESENT vs MISSING vs UNREADABLE and strips GPS details.
    Missing EXIF or software tags are strictly informational warnings, never proof of editing.
    """
    warnings: list[str] = []
    fields: Dict[str, Any] = {}
    gps_redacted = False

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            raw_exif = img.getexif()
            nested = raw_exif.get_ifd(EXIF_IFD) if raw_exif else {}
    except Exception as exc:
        return ExifReport(
            status="UNREADABLE",
            fields={},
            gps_redacted=False,
            warnings=[f"EXIF header could not be parsed safely ({exc.__class__.__name__})."],
        )

    if not raw_exif:
        return ExifReport(
            status="MISSING",
            fields={},
            gps_redacted=False,
            warnings=[
                "EXIF metadata is missing (common after messaging apps or social-media exports; not proof of manipulation)."
            ],
        )

    try:
        for tag_id, value in {**raw_exif, **nested}.items():
            tag_name = ExifTags.TAGS.get(tag_id, str(tag_id))
            if "GPS" in tag_name.upper() or tag_id == 34853:
                gps_redacted = True
                continue
            if tag_name in SAFE_EXIF_KEYS:
                clean_val = value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value)
                fields[tag_name] = clean_val[:200]
    except Exception as exc:
        return ExifReport(
            status="UNREADABLE",
            fields=fields,
            gps_redacted=gps_redacted,
            warnings=[f"Partial EXIF parse error ({exc.__class__.__name__})."],
        )

    if gps_redacted:
        warnings.append("GPS location tags were detected and automatically redacted for privacy.")
    if "Software" in fields:
        warnings.append(
            f"Software tag present ('{fields['Software']}'). Editing software tags alone do not indicate malicious manipulation."
        )
    if not fields:
        return ExifReport(
            status="MISSING",
            fields={},
            gps_redacted=gps_redacted,
            warnings=warnings + ["No standard camera or capture EXIF fields were present."],
        )

    return ExifReport(
        status="PRESENT",
        fields=fields,
        gps_redacted=gps_redacted,
        warnings=warnings,
    )
