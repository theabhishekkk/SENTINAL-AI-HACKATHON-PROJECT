from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import torch
from PIL import Image
from transformers import AutoImageProcessor, AutoModelForImageClassification

from ..config import EngineConfig, PluginSpec
from .base import BaseDetectorPlugin, LabelMappingError, validate_id2label


def resolve_torch_device(device_pref: str) -> str:
    if device_pref == "cuda":
        return "cuda" if torch.cuda.is_available() else "cpu"
    if device_pref == "cpu":
        return "cpu"
    return "cuda" if torch.cuda.is_available() else "cpu"


class HuggingFaceDetectorPlugin(BaseDetectorPlugin):
    """
    Universal Hugging Face image-classification plugin supporting:
    - 2-class ViT / SwinV2 classifiers (e.g., Real vs Fake)
    - 3-class SigLIP2 classifiers (AI vs Deepfake vs Real)
    - 1-logit binary classifiers (sigmoid output)
    """

    def __init__(self, spec: PluginSpec, config: EngineConfig):
        super().__init__(spec, config)
        self.device = resolve_torch_device(config.device)
        self.processor = None
        self.model = None
        self.id2label: Dict[int, str] = {}
        self.pos_ids: List[int] = []
        self.neg_ids: List[int] = []
        self.is_single_logit: bool = False

    def load(self) -> None:
        cache_dir = self.config.resolved_cache_dir()
        kwargs = {
            "cache_dir": str(cache_dir) if cache_dir else None,
            "local_files_only": self.config.local_files_only,
            "revision": self.spec.revision or "main",
        }
        self.processor = AutoImageProcessor.from_pretrained(self.spec.hf_model_id, **kwargs)
        self.model = AutoModelForImageClassification.from_pretrained(self.spec.hf_model_id, **kwargs)
        self.model.to(self.device)
        self.model.eval()

        num_labels = int(getattr(self.model.config, "num_labels", 0))
        raw_id2label = getattr(self.model.config, "id2label", {}) or {}
        self.id2label = {int(k): str(v) for k, v in raw_id2label.items()}

        if num_labels == 1:
            self.is_single_logit = True
        else:
            self.is_single_logit = False
            self.pos_ids, self.neg_ids = validate_id2label(self.id2label, self.spec)

        self._loaded = True

    @torch.inference_mode()
    def score_single_image(self, img: Image.Image) -> Tuple[float, Dict[str, float]]:
        if self.processor is None or self.model is None:
            raise RuntimeError("Plugin invoked before load().")

        inputs = self.processor(images=img, return_tensors="pt")
        inputs = {k: v.to(self.device) for k, v in inputs.items()}
        logits = self.model(**inputs).logits.float()

        temp = max(float(self.config.temperature), 1e-4)
        scaled = logits / temp

        if self.is_single_logit or scaled.shape[-1] == 1:
            fake_prob = float(torch.sigmoid(scaled.squeeze()).item())
            return fake_prob, {"synthetic": fake_prob, "real": 1.0 - fake_prob}

        probs = torch.softmax(scaled, dim=-1).squeeze(0).cpu().tolist()
        if len(probs) != len(self.id2label):
            raise LabelMappingError(
                f"[{self.spec.plugin_id}] Output tensor length ({len(probs)}) does not match id2label."
            )

        class_probs = {self.id2label[i]: float(probs[i]) for i in range(len(probs))}
        fake_score = float(sum(probs[i] for i in self.pos_ids))
        return fake_score, class_probs
