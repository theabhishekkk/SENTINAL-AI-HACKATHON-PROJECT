from datetime import datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Lock
from time import perf_counter
import logging
import math
import os
import warnings

import numpy as np
from PIL import Image, ImageChops, ImageFilter, ImageOps

MAX_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 24_000_000
MAX_SIDE = 1400
MODEL_DIR = Path(__file__).resolve().parent / ".models"
LOW, HIGH = 0.35, 0.65

MODEL_SPECS = (
    ("dima806/deepfake_vs_real_image_detection", "29e4cf9efc543845610045f6ba7e88e5cf9d9301", 0.45),
    ("prithivMLmods/Deep-Fake-Detector-v2-Model", "3a99ae26f52c7ac7c3a53103b6cf3a8b617f7093", 0.35),
    ("prithivMLmods/AI-vs-Deepfake-vs-Real-Siglip2", "4b0c6081b9c9d890cf0251d7a5e736adc10f2d49", 0.20),
)
VIEWS = {"Full": 0.50, "Face": 0.30, "Mirrored": 0.20}
# Read only fields used in triage. Omit GPS and camera serial numbers from reports.
EXIF_FIELDS = {
    271: "Camera make",
    272: "Camera model",
    305: "Software",
    306: "Image modification time",
    36867: "Capture time",
    36868: "Digitized time",
}


class InvalidImage(ValueError):
    pass


def read_evidence(raw):
    if not raw or len(raw) > MAX_BYTES:
        raise InvalidImage("Choose a nonempty image up to 20 MB.")
    digest = sha256(raw).hexdigest()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as original:
                if original.format not in {"JPEG", "PNG", "WEBP"}:
                    raise InvalidImage("Choose a JPEG, PNG, or WebP image.")
                if original.width * original.height > MAX_PIXELS:
                    raise InvalidImage("Choose an image up to 24 megapixels.")
                if getattr(original, "n_frames", 1) > 1:
                    raise InvalidImage("Choose a still image with one frame.")
                metadata = original.getexif()
                nested = metadata.get_ifd(34665)
                exif = {}
                for tag, label in EXIF_FIELDS.items():
                    value = nested.get(tag, metadata.get(tag))
                    if value is not None:
                        if isinstance(value, bytes):
                            value = value.decode("utf-8", errors="replace")
                        if value := str(value).strip("\x00 ")[:300]:
                            exif[label] = value
                size = list(original.size)
                media_type = Image.MIME[original.format]
                working = ImageOps.exif_transpose(original).convert("RGB")
                working.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    except (OSError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise InvalidImage("This file could not be decoded as a supported still image.") from exc
    return working, {
        "sha256": digest,
        "size_bytes": len(raw),
        "dimensions": size,
        "media_type": media_type,
        "exif": exif,
        "exif_present": bool(metadata),
        "metadata_flags": metadata_flags(exif),
    }


def metadata_flags(exif):
    flags = []
    if not exif.get("Camera model"):
        flags.append("Camera model missing. Forwarding and export can strip EXIF.")
    software = exif.get("Software", "")
    if any(name in software.lower() for name in ("adobe", "photoshop", "gimp", "lightroom", "snapseed", "affinity")):
        flags.append("EXIF lists editing software. This may reflect routine processing.")
    try:
        capture = datetime.strptime(exif.get("Capture time", ""), "%Y:%m:%d %H:%M:%S")
        modified = datetime.strptime(exif.get("Image modification time", ""), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return flags
    if capture > modified:
        flags.append("EXIF capture time is later than EXIF modification time.")
    return flags


def face_regions(image):
    try:
        import cv2
    except ImportError:
        return None, "Face detector unavailable."
    detector = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"))
    if detector.empty():
        return None, "Face detector unavailable."
    faces = detector.detectMultiScale(np.asarray(image.convert("L")), scaleFactor=1.1, minNeighbors=5,
                                      minSize=(24, 24))
    if not len(faces):
        return None, "No face crop available."
    x, y, width, height = map(int, max(faces, key=lambda face: int(face[2]) * int(face[3])))
    return (x, y, width, height), None


def image_views(image, face):
    views = {"Full": image, "Mirrored": ImageOps.mirror(image)}
    if face:
        x, y, w, h = face
        dx, dy = round(w * 0.45), round(h * 0.45)
        views["Face"] = image.crop((max(0, x - dx), max(0, y - dy),
                                    min(image.width, x + w + dx), min(image.height, y + h + dy)))
    return views


def diagnostics(image, face):
    compressed = BytesIO()
    image.save(compressed, "JPEG", quality=90)
    with Image.open(compressed) as jpeg:
        ela = ImageChops.difference(image, jpeg.convert("RGB"))
    ela_mean = float(np.asarray(ela).mean())
    gray = image.convert("L")
    residual = ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(radius=1.5)))
    values = np.asarray(residual)
    mismatch = None
    if face:
        x, y, w, h = face
        region = values[y:y + h, x:x + w]
        pixels_outside = values.size - region.size
        if pixels_outside:
            outside = (float(values.sum()) - float(region.sum())) / pixels_outside
            inside = float(region.mean())
            mismatch = abs(inside - outside) / max(inside, outside, 1.0)
    spectrum = np.log1p(np.abs(np.fft.fftshift(np.fft.fft2(np.asarray(gray, dtype=np.float32)))))
    low, high = np.percentile(spectrum, [5, 99])
    fft_view = Image.fromarray(np.clip((spectrum - low) * 255 / max(high - low, 1.0), 0, 255).astype("uint8"))
    ela_signal = min(ela_mean / 5.5, 1.0)
    noise_signal = min(mismatch / 0.45, 1.0) if mismatch is not None else None
    # FFT is shown as a diagnostic image. No unvalidated FFT cutoff is used in the score.
    signal = (ela_signal + noise_signal) / 2 if noise_signal is not None else ela_signal
    images = {
        "original": image,
        "ela": ela.point(lambda n: min(n * 12, 255)),
        "noise": ImageOps.colorize(residual.point(lambda n: min(n * 9, 255)), "#081420", "#35ddc0"),
        "fft": fft_view,
    }
    values = {"ela_mean": round(ela_mean, 6), "blur_mismatch": mismatch, "signal": round(signal, 6)}
    return images, values


def png_bytes(image):
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def identify_outcome(models, signal, low=LOW, high=HIGH):
    if any(model["score"] is None for model in models):
        return "Inconclusive", "A required model could not score this image.", None
    ensemble = sum(model["score"] * model["weight"] for model in models)
    combined = round(0.92 * ensemble + 0.08 * signal, 6)
    if len({model["vote"] for model in models}) > 1:
        return "Inconclusive", "The classifiers disagree on whether there is a manipulation signal.", combined
    if combined <= low:
        return "No strong signal", "The combined signal falls below the screening cutoff.", combined
    if combined >= high:
        return "Flag for review", "The classifiers agree and the combined signal meets the review cutoff.", combined
    return "Inconclusive", "The combined signal lies between the screening cutoffs.", combined


class ModelEngine:
    def __init__(self, directory=MODEL_DIR):
        self.directory = Path(directory)
        self.loaded = {}
        self.lock = Lock()
        self.cpu_threads = min(4, os.cpu_count() or 1)

    def score(self, model_id, views):
        import torch
        from transformers import AutoImageProcessor, AutoModelForImageClassification

        with self.lock:
            if model_id not in self.loaded:
                torch.set_num_threads(self.cpu_threads)
                local = self.directory / model_id.split("/")[-1]
                processor = AutoImageProcessor.from_pretrained(local, local_files_only=True, use_fast=False)
                model = AutoModelForImageClassification.from_pretrained(
                    local, local_files_only=True, use_safetensors=True
                ).eval()
                model.requires_grad_(False)
                self.loaded[model_id] = processor, model
            processor, model = self.loaded[model_id]
            labels = {int(index): str(label).lower() for index, label in model.config.id2label.items()}
            flagged = [index for index, label in labels.items() if label in {"ai", "fake", "deepfake"}]
            if not flagged or not set(labels.values()) & {"real", "realism"}:
                raise ValueError("Model does not declare recognized screening labels.")
            items = list(views.items())
            batch = processor(images=[image for _, image in items], return_tensors="pt")

            def infer(device):
                model.to(device)
                with torch.inference_mode():
                    logits = model(**{key: value.to(device) for key, value in batch.items()}).logits
                    return logits.float().softmax(dim=-1)[:, flagged].sum(dim=-1).cpu().tolist()

            device = "cpu"
            if torch.cuda.is_available():
                try:
                    scores = infer("cuda")
                    device = "cuda"
                except RuntimeError:
                    logging.getLogger(__name__).exception("GPU inference failed; retrying this model on CPU.")
                    model.to("cpu")
                    torch.cuda.empty_cache()
                    scores = infer("cpu")
            else:
                scores = infer("cpu")
            if not all(math.isfinite(score) and 0 <= score <= 1 for score in scores):
                raise ValueError("Model returned an invalid score.")
            return {name: score for (name, _), score in zip(items, scores, strict=True)}, device


def screen(raw, engine, low=LOW, high=HIGH):
    start = perf_counter()
    image, evidence = read_evidence(raw)
    working_size = list(image.size)
    face, face_status = face_regions(image)
    views = image_views(image, face)
    images, auxiliary = diagnostics(image, face)
    rows = []
    for model_id, revision, weight in MODEL_SPECS:
        row = {"model": model_id, "revision": revision, "weight": weight, "score": None}
        started = perf_counter()
        try:
            scores, device = engine.score(model_id, views)
            score = sum(scores[name] * VIEWS[name] for name in views) / sum(VIEWS[name] for name in views)
            row.update(score=round(score, 6), views=scores, device=device,
                       vote="Signal" if score >= 0.5 else "Low signal")
        except Exception as exc:
            logging.getLogger(__name__).info("Model unavailable: %s (%s)", model_id, type(exc).__name__)
            row["status"] = "Unavailable. Check local model files and dependencies."
        row["seconds"] = round(perf_counter() - started, 4)
        rows.append(row)
    outcome, reason, combined = identify_outcome(rows, auxiliary["signal"], low, high)
    plots = {name: png_bytes(plot) for name, plot in images.items()}
    evidence.update(
        working_dimensions=working_size, face_status=face_status, diagnostics=auxiliary, models=rows,
        outcome=outcome, reason=reason, score=combined, elapsed_seconds=round(perf_counter() - start, 4),
        thresholds={"low": low, "high": high, "vote": 0.5},
        model_weights={row["model"]: row["weight"] for row in rows}, view_weights=VIEWS,
        signal_weights={"ensemble": 0.92, "diagnostics": 0.08},
    )
    return evidence, plots
