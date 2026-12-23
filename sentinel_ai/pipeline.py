from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .config import DEFAULT_MODEL_REGISTRY, EngineConfig, PluginSpec
from .decision import decide
from .forensics import run_forensic_diagnostics
from .intake import extract_exif_from_bytes, validate_and_load_original
from .plugins.base import BaseDetectorPlugin
from .plugins.commfor_onnx import CommForOnnxPlugin
from .plugins.hf_detector import HuggingFaceDetectorPlugin
from .plugins.onnx_checks import GenDOnnxPlugin, SmaugOnnxPlugin, TruForOnnxPlugin
from .quality import assess_image_quality, prepare_working_copy
from .schemas import AnalysisResult, ModelPrediction

logger = logging.getLogger("sentinel_ai")

StageCallback = Callable[[str, str, str], None]
BACKENDS = {"hf": HuggingFaceDetectorPlugin, "onnx_commfor": CommForOnnxPlugin, "onnx_smaug": SmaugOnnxPlugin,
            "onnx_gend": GenDOnnxPlugin, "onnx_trufor": TruForOnnxPlugin}


class SentinelEngine:
    def __init__(
        self,
        config: Optional[EngineConfig] = None,
        custom_plugins: Optional[List[BaseDetectorPlugin]] = None,
        registry: Optional[Dict[str, PluginSpec]] = None,
    ):
        self.config = config or EngineConfig()
        self.registry = registry or DEFAULT_MODEL_REGISTRY
        self.device = "cpu"      # The default checks run on ONNX Runtime; PyTorch is only for the comparison models

        if custom_plugins is not None:
            self.plugins = list(custom_plugins)
        else:
            self.plugins = []
            for pid in self.config.enabled_plugins:
                if pid not in self.registry:
                    raise KeyError(f"Unknown plugin_id '{pid}' in enabled_plugins.")
                spec = self.registry[pid]
                self.plugins.append(BACKENDS[spec.backend](spec, self.config))

    def prefetch_models(self) -> Dict[str, str]:
        """Downloads and validates all enabled models into cache_dir for offline runs (M19)."""
        status: Dict[str, str] = {}
        for plugin in self.plugins:
            try:
                plugin.load()
                status[plugin.spec.plugin_id] = "loaded"
            except Exception as exc:
                status[plugin.spec.plugin_id] = f"failed: {exc}"
        return status

    def _emit(self, cb: Optional[StageCallback], stage: str, state: str, detail: str) -> None:
        if cb:
            try:
                cb(stage, state, detail)
            except Exception:
                logger.exception("Progress callback error at stage=%s", stage)

    def _config_snapshot(self) -> Dict[str, object]:
        return {
            "enabled_plugins": [p.spec.plugin_id for p in self.plugins],
            "checks": {task: {"flag_at": r.flag_at, "clear_below": r.clear_below} for task, r in self.config.rules.items()},
            "max_faces": self.config.max_faces,
            "heavy_compression_inconclusive": self.config.heavy_compression_inconclusive,
        }

    def analyze(
        self,
        original: str | Path | bytes,
        artifact_dir: Optional[str | Path] = None,
        on_stage: Optional[StageCallback] = None,
    ) -> AnalysisResult:
        """
        End-to-end 7-stage local forensic screening on one still image.
        Takes a path or the original bytes, and never modifies the original.
        """
        t_start = time.perf_counter()
        runtime_loc = f"local_{self.device}"

        # 1. Preprocess & intake validation (original bytes)
        self._emit(on_stage, "preprocess", "running", "Hashing original bytes and validating image file...")
        intake, raw_bytes, original_img = validate_and_load_original(original, self.config)
        if not intake.valid or raw_bytes is None or original_img is None:
            self._emit(on_stage, "preprocess", "failed", "; ".join(intake.errors))
            return AnalysisResult(
                status="REJECTED_INPUT",
                retryable=False,
                outcome=None,
                screening_score=None,
                primary_reason="Input rejected during validation: " + "; ".join(intake.errors),
                uncertainty_notes=[],
                scan_time_sec=round(time.perf_counter() - t_start, 3),
                runtime_location=runtime_loc,
                config_snapshot=self._config_snapshot(),
                intake=intake,
            )

        working_rgb, orientation_corrected = prepare_working_copy(original_img)
        self._emit(on_stage, "preprocess", "done", f"Verified {intake.detected_format} ({intake.width}x{intake.height}).")

        # 2. Metadata extraction (original bytes)
        self._emit(on_stage, "metadata", "running", "Extracting EXIF metadata (redacting GPS)...")
        exif = extract_exif_from_bytes(raw_bytes)
        self._emit(on_stage, "metadata", "done", f"EXIF status: {exif.status}.")

        # 3 & 4. Image quality & face detection (working copy)
        self._emit(on_stage, "quality", "running", "Measuring sharpness, exposure, and compression...")
        self._emit(on_stage, "face", "running", "Detecting suitable faces...")
        quality, face_crops = assess_image_quality(
            original_img=original_img,
            working_rgb=working_rgb,
            orientation_corrected=orientation_corrected,
            file_size_bytes=intake.file_size_bytes,
            config=self.config,
        )
        self._emit(on_stage, "quality", "done", f"Blur={quality.blur_laplacian}, BPP={quality.bits_per_pixel}.")
        if quality.face and quality.face.suitable_face_detected:
            self._emit(on_stage, "face", "done", quality.face.note)
        else:
            self._emit(on_stage, "face", "skipped", quality.face.note if quality.face else "No face detected.")

        # 5. AI model inference (sequential for memory stability on local CPU/GPU)
        self._emit(on_stage, "ai_models", "running", f"Running {len(self.plugins)} AI detector plugin(s)...")
        predictions: List[ModelPrediction] = []
        for idx, plugin in enumerate(self.plugins, start=1):
            pred = plugin.predict(working_rgb, face_crops, lambda n, total, done=idx - 1: self._emit(
                on_stage, "ai_models", "running", f"{done} of {len(self.plugins)} models finished (face {n} of {total})."))
            predictions.append(pred)
            self._emit(
                on_stage,
                "ai_models",
                "running",
                f"{idx} of {len(self.plugins)} models finished ({plugin.spec.plugin_id}: {pred.status}).",
            )
        ok_count = sum(1 for p in predictions if p.status in ("ok", "not_applicable"))
        self._emit(on_stage, "ai_models", "done" if ok_count else "failed", f"{ok_count}/{len(predictions)} models succeeded.")

        # 6. Forensic diagnostics (ELA, FFT visual, blur residual)
        self._emit(on_stage, "forensics", "running", "Generating ELA, 2D-FFT, and blur residual diagnostics...")
        diagnostics = run_forensic_diagnostics(
            working_rgb=working_rgb,
            face_report=quality.face,
            face_crop=face_crops[0] if face_crops else None,
            config=self.config,
            artifact_dir=artifact_dir,
        )
        edit_map = next((p.map_png for p in self.plugins if getattr(p, "map_png", None)), None)
        if artifact_dir and edit_map and any(p.task == "edit" and p.status == "ok" for p in predictions):
            path = Path(artifact_dir) / "edit_map.png"
            path.write_bytes(edit_map)
            diagnostics.artifacts["edit_map"] = str(path)
        self._emit(on_stage, "forensics", "done", "Diagnostics ready.")

        # 7. Decision engine (M10)
        self._emit(on_stage, "decision", "running", "Applying each check's own rule...")
        decision = decide(predictions, quality, self.config)
        self._emit(
            on_stage,
            "decision",
            "done" if decision.status == "COMPLETED" else "failed",
            decision.outcome or decision.status,
        )

        return AnalysisResult(
            status=decision.status,
            retryable=decision.retryable,
            outcome=decision.outcome,
            screening_score=decision.screening_score,
            primary_reason=decision.primary_reason,
            uncertainty_notes=decision.uncertainty_notes,
            scan_time_sec=round(time.perf_counter() - t_start, 3),
            runtime_location=runtime_loc,
            config_snapshot=self._config_snapshot(),
            intake=intake,
            exif=exif,
            quality=quality,
            models=predictions,
            checks=decision.checks,
            deciding_check=decision.deciding_check,
            diagnostics=diagnostics,
        )
