"""Detectors that run with ONNX Runtime on files made by the scripts in tools/."""
from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import onnxruntime as ort
from PIL import Image

from ..config import EngineConfig, PluginSpec
from .base import BaseDetectorPlugin


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, x))))


class ConvertedOnnxPlugin(BaseDetectorPlugin):
    def __init__(self, spec: PluginSpec, config: EngineConfig):
        super().__init__(spec, config)
        self.session: ort.InferenceSession | None = None
        self.map_png: bytes | None = None           # only the edit finder makes one

    def _options(self) -> ort.SessionOptions:
        options = ort.SessionOptions()
        options.intra_op_num_threads = self.config.threads
        return options

    def load(self) -> None:
        path = Path(self.config.cache_dir) / "converted" / self.spec.onnx_filename
        if not path.is_file():
            raise FileNotFoundError(f"{path.name} is missing. See the scripts in tools/.")
        self.session = ort.InferenceSession(str(path), self._options(), providers=["CPUExecutionProvider"])
        self._loaded = True

    def _run(self, pixels: np.ndarray) -> np.ndarray:
        if self.session is None:
            raise RuntimeError("Plugin invoked before load().")
        return self.session.run(None, {"pixel_values": pixels})[0].reshape(-1)


class SmaugOnnxPlugin(ConvertedOnnxPlugin):
    """Whole-photo AI detector. Looks at up to three 528 px crops along the long side, as its authors do."""
    CROP, SIDE, PATCH = 528, 576, 16

    def crops(self, img: Image.Image) -> List[Image.Image]:
        w, h = img.size
        scale = self.SIDE / min(w, h) if min(w, h) > self.SIDE else self.CROP / min(w, h) if min(w, h) < self.CROP else 1
        if scale != 1:
            img = img.resize((max(self.CROP, math.ceil(w * scale)), max(self.CROP, math.ceil(h * scale))),
                             Image.Resampling.LANCZOS if scale < 1 else Image.Resampling.BICUBIC)
            w, h = img.size
        cx, cy = (w - self.CROP) // 2, (h - self.CROP) // 2
        corners = [(cx, cy)]
        if max(w, h) / min(w, h) > 1.25:              # nearly square photos: three crops would be almost the same picture
            corners += [(0, cy), (w - self.CROP, cy)] if w >= h else [(cx, 0), (cx, h - self.CROP)]
        return [img.crop((x, y, x + self.CROP, y + self.CROP)) for x, y in corners]

    def score_single_image(self, img: Image.Image) -> Tuple[float, Dict[str, float]]:
        n, p, logits = self.CROP // self.PATCH, self.PATCH, []
        for crop in self.crops(img.convert("RGB")):
            a = np.asarray(crop, np.float32) / 255.0
            a = a.reshape(n, p, n, p, 3).transpose(0, 2, 1, 3, 4).reshape(1, n * n, p * p * 3)
            logits.append(float(self._run(a)[0]))
        score = sigmoid(sum(logits) / len(logits))
        return score, {"AI-generated": score, "real": 1.0 - score}


class GenDOnnxPlugin(ConvertedOnnxPlugin):
    """Face-swap detector (GenD, CLIP ViT-L/14). Expects one face crop."""
    MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
    STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)

    def score_single_image(self, img: Image.Image) -> Tuple[float, Dict[str, float]]:
        img = img.convert("RGB")
        w, h = img.size
        scale = 224 / min(w, h)
        img = img.resize((max(224, int(w * scale)), max(224, int(h * scale))), Image.Resampling.BICUBIC)
        left, top = (img.width - 224) // 2, (img.height - 224) // 2
        a = (np.asarray(img.crop((left, top, left + 224, top + 224)), np.float32) / 255.0 - self.MEAN) / self.STD
        real, fake = self._run(a.transpose(2, 0, 1)[None])
        score = sigmoid(float(fake - real))
        return score, {"altered face": score, "real": 1.0 - score}


class TruForOnnxPlugin(ConvertedOnnxPlugin):
    """Edit finder (TruFor, GRIP-UNINA, CVPR 2023). Gives one value for the photo and a map of possible edited areas."""
    SIDE = 768                     # larger is slower and needs more memory; smaller hides small edits

    def _options(self) -> ort.SessionOptions:
        options = super()._options()
        options.enable_cpu_mem_arena = False        # photo sizes differ, so give the memory back after each photo
        options.enable_mem_pattern = False
        return options

    def score_single_image(self, img: Image.Image) -> Tuple[float, Dict[str, float]]:
        self.map_png = None
        img = img.convert("RGB")
        img.thumbnail((self.SIDE, self.SIDE), Image.Resampling.LANCZOS)
        pixels = np.asarray(img, np.float32)
        if self.session is None:
            raise RuntimeError("Plugin invoked before load().")
        area, confidence, value = self.session.run(None, {"image": pixels.transpose(2, 0, 1)[None] / 256.0})
        shade = np.clip(area[0] * confidence[0], 0, 1)[..., None]
        out = io.BytesIO()
        Image.fromarray((pixels * 0.6 * (1 - shade) + np.array([255, 40, 40]) * shade).astype(np.uint8)).save(out, "PNG")
        self.map_png = out.getvalue()
        score = float(value.reshape(-1)[0])
        return score, {"edited area": score, "no edit found": 1.0 - score}
