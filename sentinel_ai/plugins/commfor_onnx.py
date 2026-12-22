from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Dict, Tuple

import numpy as np
import onnxruntime as ort
from huggingface_hub import hf_hub_download
from PIL import Image

from ..config import EngineConfig, PluginSpec
from .base import BaseDetectorPlugin, validate_id2label


def _stable_sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


class CommForOnnxPlugin(BaseDetectorPlugin):
    """
    ONNX Runtime plugin for Community Forensics frontier checkpoints
    (e.g., Thermostatic/community-forensics-frontier-detector-2026-08).
    Reads preprocessing (short-edge 440 -> center crop 384, mean/std) from config.json
    and calibrated logit slope/intercept from calibrator.json.
    """

    def __init__(self, spec: PluginSpec, config: EngineConfig):
        super().__init__(spec, config)
        self.session: ort.InferenceSession | None = None
        self.input_name: str = ""
        self.short_edge: int = 440
        self.crop_size: int = 384
        self.rescale_factor: float = 1.0 / 255.0
        self.mean: np.ndarray = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        self.std: np.ndarray = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        self.slope: float = 1.0
        self.intercept: float = -0.7403357915937764

    def load(self) -> None:
        if not self.spec.onnx_filename:
            raise ValueError(f"[{self.spec.plugin_id}] onnx_filename is required for onnx_commfor backend.")

        cache_dir = self.config.resolved_cache_dir()
        dl_kwargs = {
            "repo_id": self.spec.hf_model_id,
            "cache_dir": str(cache_dir) if cache_dir else None,
            "local_files_only": self.config.local_files_only,
            "revision": self.spec.revision,
        }

        onnx_path = hf_hub_download(filename=self.spec.onnx_filename, **dl_kwargs)
        cfg_path = hf_hub_download(filename="config.json", **dl_kwargs)
        cal_path = hf_hub_download(filename="calibrator.json", **dl_kwargs)

        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        cal = json.loads(Path(cal_path).read_text(encoding="utf-8"))

        # Validate label polarity if id2label is exposed in config.json
        raw_labels = cfg.get("id2label") or cfg.get("labels")
        if isinstance(raw_labels, dict) and raw_labels:
            validate_id2label({int(k): str(v) for k, v in raw_labels.items()}, self.spec)

        # Read preprocessing constants defensively
        prep = cfg.get("preprocessing", cfg)
        self.short_edge = int(prep.get("resize_short_edge", prep.get("short_edge", 440)))
        self.crop_size = int(prep.get("crop_size", prep.get("image_size", 384)))
        self.rescale_factor = float(cfg.get("rescale_factor", prep.get("rescale_factor", 1.0 / 255.0)))

        mean_vals = prep.get("image_mean") or prep.get("mean") or cfg.get("image_mean") or cfg.get("mean")
        std_vals = prep.get("image_std") or prep.get("std") or cfg.get("image_std") or cfg.get("std")
        if isinstance(mean_vals, list) and len(mean_vals) == 3:
            self.mean = np.array(mean_vals, dtype=np.float32)
        if isinstance(std_vals, list) and len(std_vals) == 3:
            self.std = np.array(std_vals, dtype=np.float32)

        self.slope = float(cal.get("slope", 1.0))
        self.intercept = float(cal.get("intercept", -0.7403357915937764))

        avail = ort.get_available_providers()
        if self.config.device in ("auto", "cuda") and "CUDAExecutionProvider" in avail:
            providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        else:
            providers = ["CPUExecutionProvider"]

        self.session = ort.InferenceSession(onnx_path, providers=providers)
        self.input_name = self.session.get_inputs()[0].name
        self._loaded = True

    def _preprocess(self, img: Image.Image) -> np.ndarray:
        rgb = img.convert("RGB")
        w, h = rgb.size
        if w <= h:
            new_w = self.short_edge
            new_h = max(self.crop_size, int(round(h * (self.short_edge / float(w)))))
        else:
            new_h = self.short_edge
            new_w = max(self.crop_size, int(round(w * (self.short_edge / float(h)))))

        resized = rgb.resize((new_w, new_h), Image.Resampling.BICUBIC)
        left = (new_w - self.crop_size) // 2
        top = (new_h - self.crop_size) // 2
        cropped = resized.crop((left, top, left + self.crop_size, top + self.crop_size))

        arr = np.asarray(cropped, dtype=np.float32) * self.rescale_factor
        arr = (arr - self.mean) / self.std
        return np.transpose(arr, (2, 0, 1))[None, :, :, :].astype(np.float32)

    def score_single_image(self, img: Image.Image) -> Tuple[float, Dict[str, float]]:
        if self.session is None:
            raise RuntimeError("Plugin invoked before load().")

        tensor = self._preprocess(img)
        raw_out = self.session.run(None, {self.input_name: tensor})[0]
        raw_logit = float(np.asarray(raw_out).reshape(-1)[0])

        temp = max(float(self.config.temperature), 1e-4)
        calibrated_logit = (self.slope * raw_logit + self.intercept) / temp
        fake_prob = _stable_sigmoid(calibrated_logit)
        return fake_prob, {"AI-generated": fake_prob, "real": 1.0 - fake_prob}
