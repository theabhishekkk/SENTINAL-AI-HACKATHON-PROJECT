"""Run the sentinel_ai engine and return its results in the workbench report format."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter
import logging

from screening import InvalidImage, diagnostics, png_bytes, read_evidence

ARTIFACTS = {"original": "original", "ela": "ela", "noise": "blur_residual", "fft": "fft"}


class PluginEngine:
    """Load sentinel_ai on first use so the workbench can start without the model packages."""

    def __init__(self, engine=None):
        self.engine = engine
        self.lock = Lock()

    def analyze(self, path, artifact_dir):
        with self.lock:
            if self.engine is None:
                from sentinel_ai import EngineConfig, SentinelEngine

                self.engine = SentinelEngine(EngineConfig(local_files_only=True))
            return self.engine.analyze(path, artifact_dir=artifact_dir)

    def spec(self, plugin_id):
        return next(plugin.spec for plugin in self.engine.plugins if plugin.spec.plugin_id == plugin_id)

    def device(self, plugin_id):
        plugin = next(plugin for plugin in self.engine.plugins if plugin.spec.plugin_id == plugin_id)
        return getattr(plugin, "device", "cpu")


def model_row(prediction, engine):
    row = {"model": prediction.model_version, "revision": engine.spec(prediction.plugin_id).revision,
           "score": None, "seconds": round(prediction.latency_ms / 1000, 4)}
    if prediction.status == "ok":
        rule = engine.engine.config.rules[prediction.task]
        row.update(
            score=prediction.score, device=engine.device(prediction.plugin_id),
            views={"Face" if prediction.task == "face" else "Full": prediction.score},
            vote="Signal" if prediction.score >= rule.flag_at else "Low signal" if prediction.score < rule.clear_below else "Uncertain",
        )
    elif prediction.status == "not_applicable":
        row["status"] = "Not checked: no suitable face."
    else:
        logging.getLogger(__name__).warning("Model unavailable: %s (%s)", prediction.plugin_id, prediction.error)
        row["status"] = "Unavailable. Check local model files and dependencies."
    return row


def screen_with_plugin(raw, engine):
    start = perf_counter()
    image, evidence = read_evidence(raw)
    with TemporaryDirectory(prefix="sentinel-") as folder:
        source = Path(folder) / "evidence"
        source.write_bytes(raw)
        try:
            result = engine.analyze(source, Path(folder) / "views")
        except ImportError:
            logging.getLogger(__name__).exception("The sentinel_ai dependencies are not installed.")
            images, _ = diagnostics(image, None)
            evidence.update(
                working_dimensions=list(image.size), face_status="Face detection did not run.", models=[],
                outcome="Inconclusive", score=None, elapsed_seconds=round(perf_counter() - start, 4),
                reason="The plugin engine is unavailable. Install requirements-models.txt.",
            )
            return evidence, {name: png_bytes(view) for name, view in images.items()}
        if result.status == "REJECTED_INPUT":
            raise InvalidImage(" ".join(result.intake.errors))
        report = result.to_dict()
        paths = report["diagnostics"].pop("artifacts")
        plots = {name: Path(paths[key]).read_bytes() for name, key in ARTIFACTS.items()}
    face = result.quality.face
    evidence.update(
        working_dimensions=[result.quality.width, result.quality.height],
        face_status=None if face.suitable_face_detected else face.note,
        diagnostics=report["diagnostics"], quality=report["quality"], checks=report["checks"],
        models=[model_row(prediction, engine) for prediction in result.models],
        # A technical failure has no outcome. The workbench reports missing signals as Inconclusive.
        outcome=result.outcome or "Inconclusive", reason=result.primary_reason,
        uncertainty_notes=result.uncertainty_notes,
        score=result.screening_score,
        engine_status=result.status, engine_config=result.config_snapshot,
        elapsed_seconds=round(perf_counter() - start, 4),
    )
    return evidence, plots
