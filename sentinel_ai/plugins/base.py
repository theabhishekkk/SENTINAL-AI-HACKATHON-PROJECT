from __future__ import annotations

import math
import time
from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageOps

from ..config import EngineConfig, PluginSpec
from ..schemas import ModelPrediction


class LabelMappingError(ValueError):
    """Raised when a model exposes unknown or unmapped output class labels."""


def validate_id2label(
    id2label: Dict[int, str],
    spec: PluginSpec,
) -> Tuple[List[int], List[int]]:
    """
    Validates every label in a classifier's output head.
    Rejects unknown labels rather than silently misinterpreting them (M08).
    Returns (positive_indices, negative_indices).
    """
    if not id2label:
        raise LabelMappingError(f"[{spec.plugin_id}] Empty id2label mapping.")

    pos_set = {lbl.strip().lower() for lbl in spec.positive_labels}
    neg_set = {lbl.strip().lower() for lbl in spec.negative_labels}

    pos_ids: List[int] = []
    neg_ids: List[int] = []
    unknown: List[str] = []

    for idx_raw, name_raw in id2label.items():
        idx = int(idx_raw)
        norm = str(name_raw).strip().lower()
        if norm in pos_set:
            pos_ids.append(idx)
        elif norm in neg_set:
            neg_ids.append(idx)
        else:
            unknown.append(f"{idx}:{name_raw}")

    if unknown:
        raise LabelMappingError(
            f"[{spec.plugin_id}] Unknown class label(s) rejected: {', '.join(unknown)}"
        )
    if not pos_ids or not neg_ids:
        raise LabelMappingError(
            f"[{spec.plugin_id}] Incomplete label polarity (pos={pos_ids}, neg={neg_ids})."
        )
    return pos_ids, neg_ids


def check_scores(*scores: Optional[float]) -> None:
    """Reject NaN, infinity and values outside 0 to 1, so they count as a technical failure."""
    for score in scores:
        if score is not None and not (math.isfinite(score) and 0.0 <= score <= 1.0):
            raise ValueError(f"Model returned an invalid score ({score}).")


class BaseDetectorPlugin(ABC):
    def __init__(self, spec: PluginSpec, config: EngineConfig):
        self.spec = spec
        self.config = config
        self._loaded = False
        self._load_error: Optional[str] = None

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @abstractmethod
    def load(self) -> None:
        """Loads weights and validates label mapping."""

    @abstractmethod
    def score_single_image(self, img: Image.Image) -> Tuple[float, Dict[str, float]]:
        """
        Scores one RGB PIL image.
        Returns (fake_score_0_to_1, class_probabilities_dict).
        """

    def predict_with_tta(
        self,
        working_rgb: Image.Image,
        face_crop: Optional[Image.Image],
        face_area_ratio: Optional[float] = None,
    ) -> ModelPrediction:
        """
        Runs full-frame, horizontal-mirror, and (only if detected) face-crop views.
        On wide shots (face < 8% of frame), face-centric models weight the face crop
        and mirrored face crop heavily so downscaling doesn't destroy facial detail.
        Never fabricates scores when unloaded or failing.
        """
        t0 = time.perf_counter()
        if not self._loaded:
            try:
                self.load()
            except LabelMappingError as exc:
                return ModelPrediction(
                    plugin_id=self.spec.plugin_id,
                    model_version=self.spec.hf_model_id,
                    required=self.spec.required,
                    weight=self.spec.weight,
                    status="invalid_labels",
                    views={"full": None, "mirror": None, "face": None, "weighted": None},
                    error=str(exc),
                )
            except Exception as exc:
                self._load_error = f"{exc.__class__.__name__}: {exc}"
                return ModelPrediction(
                    plugin_id=self.spec.plugin_id,
                    model_version=self.spec.hf_model_id,
                    required=self.spec.required,
                    weight=self.spec.weight,
                    status="unavailable",
                    views={"full": None, "mirror": None, "face": None, "weighted": None},
                    error=self._load_error,
                )

        try:
            full_score, full_probs = self.score_single_image(working_rgb)
            mirror_score, _ = self.score_single_image(ImageOps.mirror(working_rgb))

            face_score: Optional[float] = None
            is_wide_shot = (face_area_ratio is not None) and (face_area_ratio < 0.08)

            if face_crop is not None:
                face_score, face_probs = self.score_single_image(face_crop)
                if self.spec.view_mode == "face_centric" and is_wide_shot:
                    face_mirror_score, _ = self.score_single_image(ImageOps.mirror(face_crop))
                    weighted = (0.70 * face_score) + (0.20 * face_mirror_score) + (0.10 * full_score)
                    full_probs = face_probs
                else:
                    active_weights = {
                        "full": self.config.view_weights["full"],
                        "mirror": self.config.view_weights["mirror"],
                        "face": self.config.view_weights["face"],
                    }
                    w_sum = sum(active_weights.values())
                    weighted = (
                        full_score * active_weights["full"]
                        + mirror_score * active_weights["mirror"]
                        + face_score * active_weights["face"]
                    ) / w_sum
            else:
                active_weights = {
                    "full": self.config.view_weights["full"],
                    "mirror": self.config.view_weights["mirror"],
                }
                w_sum = sum(active_weights.values())
                weighted = (
                    full_score * active_weights["full"]
                    + mirror_score * active_weights["mirror"]
                ) / w_sum

            check_scores(full_score, mirror_score, face_score, weighted)
            if weighted >= self.config.cutoff_high:
                vote = "flag"
            elif weighted < self.config.cutoff_low:
                vote = "clear"
            else:
                vote = "uncertain"

            latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return ModelPrediction(
                plugin_id=self.spec.plugin_id,
                model_version=self.spec.hf_model_id,
                required=self.spec.required,
                weight=self.spec.weight,
                status="ok",
                views={
                    "full": round(full_score, 4),
                    "mirror": round(mirror_score, 4),
                    "face": round(face_score, 4) if face_score is not None else None,
                    "weighted": round(weighted, 4),
                },
                class_probabilities={k: round(v, 4) for k, v in full_probs.items()},
                vote=vote,
                latency_ms=latency_ms,
                error=None,
            )
        except LabelMappingError as exc:
            return ModelPrediction(
                plugin_id=self.spec.plugin_id,
                model_version=self.spec.hf_model_id,
                required=self.spec.required,
                weight=self.spec.weight,
                status="invalid_labels",
                views={"full": None, "mirror": None, "face": None, "weighted": None},
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
                error=str(exc),
            )
        except Exception as exc:
            return ModelPrediction(
                plugin_id=self.spec.plugin_id,
                model_version=self.spec.hf_model_id,
                required=self.spec.required,
                weight=self.spec.weight,
                status="error",
                views={"full": None, "mirror": None, "face": None, "weighted": None},
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
                error=f"{exc.__class__.__name__}: {exc}",
            )


class MockDetectorPlugin(BaseDetectorPlugin):
    """Deterministic in-memory plugin for unit/acceptance tests without HF downloads."""

    def __init__(
        self,
        spec: PluginSpec,
        config: EngineConfig,
        fixed_score: float = 0.2,
        fail_load: bool = False,
        custom_id2label: Optional[Dict[int, str]] = None,
    ):
        super().__init__(spec, config)
        self.fixed_score = fixed_score
        self.fail_load = fail_load
        self.custom_id2label = custom_id2label or {0: "Real", 1: "Deepfake"}

    def load(self) -> None:
        if self.fail_load:
            raise RuntimeError("Simulated offline/missing model failure.")
        validate_id2label(self.custom_id2label, self.spec)
        self._loaded = True

    def score_single_image(self, img: Image.Image) -> Tuple[float, Dict[str, float]]:
        return self.fixed_score, {"Real": 1.0 - self.fixed_score, "Deepfake": self.fixed_score}
