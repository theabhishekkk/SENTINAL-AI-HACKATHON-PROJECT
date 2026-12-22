"""P3 Readiness checks + P4 Screening: what the backend needs from an engine.

The backend only needs an object that follows `ScreeningEngine`. `PluginEngine` (plugin_engine.py) runs the
real models. `StubEngine` is for tests and the hosted demo: it walks through the seven stages and returns
deterministic sample scores worked out from the file's hash.
"""
import hashlib
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from . import outcome

STAGES = ["Preprocess", "Metadata", "Quality", "Face", "AI models", "Forensics", "Decision"]
VIEW_WEIGHTS = {"Full": 0.50, "Face": 0.30, "Mirrored": 0.20}
MODELS = (
    ("dima806/deepfake_vs_real_image_detection", "ViT deepfake vs real", 0.45),
    ("prithivMLmods/Deep-Fake-Detector-v2-Model", "Deep-Fake-Detector-v2", 0.35),
    ("prithivMLmods/AI-vs-Deepfake-vs-Real-Siglip2", "SigLIP2 AI vs deepfake vs real", 0.20),
)


@dataclass
class Limitation:
    text: str
    blocking: bool = False   # True: the image cannot be screened reliably, so the outcome is Inconclusive


@dataclass
class Observation:
    """What screening found for one image. The outcome itself is decided later, in P5."""
    models: list            # [{model, name, weight, views: {Full, Face, Mirrored}, score, vote, status}]
    face: dict              # {found: bool, box: [x0, y0, x1, y1] or None}
    diagnostics: dict       # {ela_mean, blur_mismatch, signal}; signal feeds the 92/8 blend
    limitations: list = field(default_factory=list)   # [Limitation]
    plots: dict = field(default_factory=dict)          # {name: PNG bytes} for W08 tiles
    elapsed_seconds: float = 0.0
    details: dict = field(default_factory=dict)        # engine-specific: decision, agreement, quality

    def to_dict(self):
        return {"models": self.models, "face": self.face, "diagnostics": self.diagnostics,
                "limitations": [{"text": l.text, "blocking": l.blocking} for l in self.limitations],
                "elapsed_seconds": self.elapsed_seconds, "details": self.details}


class ScreeningUnavailable(RuntimeError):
    """The models stopped or are missing (BU-12): the image goes back to the queue, first in line, and the queue
    waits until the readiness check passes again. No conclusion is drawn and the image is not marked Failed."""


class ScreeningRejected(ValueError):
    """The engine can't accept this image. Trying again won't help, so it fails at once with this message."""


class ScreeningEngine(ABC):
    name = "abstract"
    version = "0"
    models = MODELS          # (repo, name, weight) for each model
    simulated = False

    def decide(self, observation):
        """P5: (outcome, reason, combined, strength) for one observation dict."""
        return outcome.decide(observation)

    def thresholds(self):
        """The cutoffs and blend that decide() uses, for the case report."""
        return {"no_strong_signal_at_or_below": outcome.LOW, "flag_for_review_at_or_above": outcome.HIGH,
                "blend": {"ai": outcome.BLEND_AI, "forensic": outcome.BLEND_FORENSIC}}

    def settings(self):
        """The model settings each image records (P4-B: no runs, so every image keeps its own)."""
        return {"engine": self.name, "version": self.version,
                "models": [{"model": m, "weight": w} for m, _, w in self.models], "view_weights": VIEW_WEIGHTS}

    def available(self):
        """Quick check before each image: are the models still loaded?"""
        return True

    def self_test(self):
        """2b readiness self-test (BU-12): run a built-in test image (never evidence) through each of the three
        models and the face detector; each must load and return a valid result. A real engine overrides this.
        Returns {"ok": bool, "failed": the part that failed or None, "simulated": bool}."""
        ok = bool(self.available())
        return {"ok": ok, "failed": None if ok else "the screening models", "simulated": False}

    def model_states(self):
        """One status per model for Settings (P3-F): loaded, or not available."""
        state = "Loaded on this machine" if self.available() else "Not available: could not load"
        return {m: state for m, _, _ in self.models}

    @abstractmethod
    def screen(self, original: bytes, working_path: str, progress) -> Observation:
        """Screen one image. Call progress(stage_name) as each of STAGES starts; an optional second
        text says how far it is. progress() raises when the analysis was cancelled: let it through (BU-16)."""


class StubEngine(ScreeningEngine):
    """Simulated screening: same file, same sample scores. Nothing here is a real finding."""
    name = "stub"
    version = "1"
    simulated = True

    def __init__(self, seconds_per_stage=1.2):
        self.seconds_per_stage = seconds_per_stage

    def model_states(self):
        return {m: "Simulated by the stub engine (not loaded)" for m, _, _ in MODELS}

    def self_test(self):
        result = super().self_test()
        result["simulated"] = True                 # no models to test: the stub passes while it is available
        return result

    def screen(self, original, working_path, progress):
        start = time.perf_counter()
        b = hashlib.sha256(b"sentinel-stub:" + hashlib.sha256(original).digest()).digest()
        face_found = b[6] >= 60
        for stage in STAGES:
            progress(stage)
            time.sleep(self.seconds_per_stage)
        clamp = lambda v: round(min(0.98, max(0.02, v)), 4)
        base = b[0] / 255
        models = []
        for i, (model, name, weight) in enumerate(MODELS):
            m = base + (b[1 + i] / 255 - 0.5) * 0.45
            views = {"Full": clamp(m + (b[9 + i] / 255 - 0.5) * 0.12),
                     "Face": clamp(m + (b[12 + i] / 255 - 0.5) * 0.2) if face_found else None,
                     "Mirrored": clamp(m + (b[15 + i] / 255 - 0.5) * 0.12)}
            used = {k: w for k, w in VIEW_WEIGHTS.items() if views[k] is not None}
            score = round(sum(views[k] * w for k, w in used.items()) / sum(used.values()), 4)
            models.append({"model": model, "name": name, "weight": weight, "views": views, "score": score,
                           "vote": "Signal" if score >= 0.5 else "Low signal", "status": "ok"})
        ela, blur = round(b[4] / 255, 4), round(b[5] / 255, 4)
        limitations = [] if face_found else [Limitation("No face found, so face-based checks were skipped")]
        return Observation(models=models, face={"found": face_found, "box": None},
                           diagnostics={"ela_mean": ela, "blur_mismatch": blur, "signal": round((ela + blur) / 2, 4)},
                           limitations=limitations, elapsed_seconds=round(time.perf_counter() - start, 3))
