from __future__ import annotations

import math
import time
from abc import ABC, abstractmethod
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image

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
        if score is None or not (math.isfinite(score) and 0.0 <= score <= 1.0):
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

    def _prediction(self, status: str, started: float, **values) -> ModelPrediction:
        return ModelPrediction(plugin_id=self.spec.plugin_id, model_version=self.spec.hf_model_id, required=self.spec.required,
                               task=self.spec.task, status=status,
                               latency_ms=round((time.perf_counter() - started) * 1000.0, 1), **values)

    def predict(self, working_rgb: Image.Image, face_crops: Sequence[Image.Image] = (),
                on_face: Optional[Callable[[int, int], None]] = None) -> ModelPrediction:
        """
        Whole-photo models score the photo once. Face models score every face crop, and the highest value counts.
        on_face is called before each face, so a long group photo can be cancelled between faces.
        Never makes up a score when the model is not loaded or fails.
        """
        t0 = time.perf_counter()
        try:
            if not self._loaded:
                try:
                    self.load()
                except LabelMappingError:
                    raise
                except Exception as exc:
                    self._load_error = f"{exc.__class__.__name__}: {exc}"
                    return self._prediction("unavailable", t0, error=self._load_error)
            if self.spec.task == "face":
                if not face_crops:
                    return self._prediction("not_applicable", t0)
                results = []
                for n, face in enumerate(face_crops, start=1):
                    if on_face:
                        on_face(n, len(face_crops))
                    results.append(self.score_single_image(face))
            else:
                results = [self.score_single_image(working_rgb)]
            check_scores(*(score for score, _ in results))
            score, classes = max(results, key=lambda r: r[0])
            return self._prediction("ok", t0, score=round(score, 4),
                                    face_scores=[round(s, 4) for s, _ in results] if self.spec.task == "face" else [],
                                    class_probabilities={k: round(v, 4) for k, v in classes.items()})
        except LabelMappingError as exc:
            return self._prediction("invalid_labels", t0, error=str(exc))
        except Exception as exc:
            return self._prediction("error", t0, error=f"{exc.__class__.__name__}: {exc}")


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
