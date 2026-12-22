"""The real screening engine: runs the team's sentinel_ai plugin and maps its result into an Observation."""
import io
import re
import tempfile
import threading
import time
from pathlib import Path

from PIL import Image

from .screening import Limitation, Observation, ScreeningEngine, ScreeningRejected, ScreeningUnavailable

NAMES = {"swinv2_detector": "SwinV2 AI image detector", "commfor_frontier": "Community Forensics ViT",
         "siglip2_3class": "SigLIP2 AI vs deepfake vs real"}
STAGES = {"preprocess": "Preprocess", "metadata": "Metadata", "quality": "Quality", "face": "Face",
          "ai_models": "AI models", "forensics": "Forensics", "decision": "Decision"}
VIEWS = {"full": "Full", "face": "Face", "mirror": "Mirrored"}
VOTES = {"flag": "Signal", "clear": "Low signal", "uncertain": "Uncertain"}
PLOTS = {"face_crop": "face", "ela": "ela", "blur_residual": "noise", "fft": "fft"}
HEAVY = "It looks heavily compressed, as forwarded photos often are, and that can mislead the models. Ask for the original file."
NO_FACE = "No face was found. The app needs a clear face for a firm result, so this one can only be Inconclusive."
OTHER_FACES = 4                 # besides the largest one, to keep the time per photo bounded
STRONG_MARGIN = 0.10            # P4-C2: this far past a cutoff is strong, nearer is moderate


class PluginEngine(ScreeningEngine):
    name = "sentinel_ai"
    version = "0.1.0"

    def __init__(self, engine=None):
        if engine is None:
            from sentinel_ai import EngineConfig, SentinelEngine
            engine = SentinelEngine(EngineConfig(local_files_only=True))
        self.engine = engine
        self.models = tuple((p.spec.hf_model_id, NAMES.get(p.spec.plugin_id, p.spec.plugin_id), p.spec.weight)
                            for p in engine.plugins)
        self._lock = threading.Lock()

    def settings(self):
        return {"engine": self.name, "version": self.version, "device": self.engine.device,
                "models": [{"model": p.spec.hf_model_id, "revision": p.spec.revision, "weight": p.spec.weight}
                           for p in self.engine.plugins],
                **self.engine._config_snapshot()}

    def thresholds(self):
        c = self.engine.config
        return {"no_strong_signal_below": c.cutoff_low, "flag_for_review_at_or_above": c.cutoff_high,
                "disagreement_spread_at_or_above": c.disagreement_threshold,
                "blend": {"ai": c.ai_weight, "forensic": c.diagnostic_weight}}

    def available(self):
        return all(p.is_loaded for p in self.engine.plugins)

    def model_states(self):
        return {p.spec.hf_model_id: "Loaded on this machine" if p.is_loaded else "Not available: could not load"
                for p in self.engine.plugins}

    def self_test(self):
        """Load each model once, then run a built-in image through it and through the face detector."""
        from sentinel_ai.plugins.base import check_scores
        from sentinel_ai.quality import detect_face
        image = Image.linear_gradient("L").convert("RGB")
        with self._lock:
            for (_, name, _), plugin in zip(self.models, self.engine.plugins):
                try:
                    if not plugin.is_loaded:
                        plugin.load()
                    check_scores(plugin.score_single_image(image)[0])
                except Exception as exc:
                    print(f"Self-test failed for {name}: {type(exc).__name__}: {exc}", flush=True)
                    return {"ok": False, "failed": name, "simulated": False}
            try:
                detect_face(image, self.engine.config)
            except Exception as exc:
                print(f"Self-test failed for the face detector: {type(exc).__name__}: {exc}", flush=True)
                return {"ok": False, "failed": "the face detector", "simulated": False}
        return {"ok": True, "failed": None, "simulated": False}

    def screen(self, original, working_path, progress):
        start = time.perf_counter()

        def on_stage(stage, state, detail):
            if state == "running":
                finished = re.match(r"\d+ of \d+ models", detail or "")
                progress(STAGES[stage], f"{finished.group()} done" if finished else "")

        with self._lock, tempfile.TemporaryDirectory(prefix="sentinel-") as folder:
            result = self.engine.analyze(original, artifact_dir=folder, on_stage=on_stage)
            if result.status == "REJECTED_INPUT":
                raise ScreeningRejected(" ".join(result.intake.errors))
            if result.status != "COMPLETED":
                if any(m.status == "unavailable" for m in result.models):
                    raise ScreeningUnavailable(result.primary_reason)
                raise RuntimeError(result.primary_reason)
            data = result.to_dict()
            files = data["diagnostics"].pop("artifacts")
            plots = {name: Path(files[key]).read_bytes() for key, name in PLOTS.items() if files.get(key)}
            others = self._other_faces(original, result, plots, progress)
        return self._observation(result, data, plots, working_path, time.perf_counter() - start, others)

    def _other_faces(self, original, result, plots, progress):
        """In a group photo, run the models on every other face too. They don't enter the combined value, but a signal
        on one of them, or a face that could not be checked, stops the photo from reading "No Strong Signal"."""
        if result.quality.face.face_count < 2:
            return []
        from sentinel_ai.plugins.base import check_scores
        from sentinel_ai.quality import crop_face, find_faces, prepare_working_copy
        c = self.engine.config
        photo, _ = prepare_working_copy(Image.open(io.BytesIO(original)))
        out = []
        for n, box in enumerate(find_faces(photo, c)[0][1:], start=2):
            if min(box[2:]) < c.min_face_size_px or len(out) == OTHER_FACES:
                break
            progress("Decision", f"checking face {n}")          # also where Cancel analysis can stop it
            crop, scores = crop_face(photo, box), []
            try:
                for p in self.engine.plugins:
                    score = p.score_single_image(crop)[0]
                    check_scores(score)
                    scores.append(score)
                total = sum(p.spec.weight for p in self.engine.plugins)
                value = round(sum(s * p.spec.weight for s, p in zip(scores, self.engine.plugins)) / total, 4)
                vote = VOTES["flag" if value >= c.cutoff_high else "clear" if value < c.cutoff_low else "uncertain"]
            except Exception as exc:
                print(f"Face {n} could not be checked: {type(exc).__name__}: {exc}", flush=True)
                value, vote = None, "Not checked"
            crop.thumbnail((240, 240))
            png = io.BytesIO()
            crop.save(png, "PNG")
            plots[f"face_{n}"] = png.getvalue()
            out.append({"face": n, "value": value, "vote": vote, "scores": [round(s, 4) for s in scores]})
        return out

    def _observation(self, result, data, plots, working_path, seconds, others=()):
        revisions = {p.spec.plugin_id: p.spec.revision for p in self.engine.plugins}
        models = [{"model": m.model_version, "revision": revisions[m.plugin_id],
                   "name": NAMES.get(m.plugin_id, m.plugin_id), "weight": m.weight,
                   "views": {label: m.views.get(key) for key, label in VIEWS.items()},
                   "score": m.views["weighted"], "vote": VOTES[m.vote], "status": m.status} for m in result.models]
        face, box = result.quality.face, None
        if face.suitable_face_detected:
            with Image.open(working_path) as working:             # the box is saved in working copy pixels
                scale = working.width / result.quality.width
            x, y, w, h = face.selected_bbox
            box = [round(v * scale) for v in (x, y, x + w, y + h)]
        d = data["diagnostics"]
        notes, outcome, reason = list(result.uncertainty_notes), result.outcome, result.primary_reason
        if face.face_count > 1:
            notes = [n for n in notes if not n.startswith("Multiple faces detected")]
            left = face.face_count - 1 - len(others) if face.suitable_face_detected else 0
            notes.append(f"{face.face_count} faces found. The main result uses the largest one."
                         + (f" Checked on their own: {len(others)}." if others else "")
                         + (f" Not checked, too small or too many: {left}." if left else ""))
        plain = lambda n: (HEAVY if n.startswith("Heavy recompression suspected") else
                           NO_FACE if n.startswith("No face detected.") else n)
        notes = [plain(n) for n in notes]
        value, c = round(result.screening_score / 100, 4), self.engine.config
        if outcome == "Flag for Review":
            reason = f"The three models agree, and the combined value {value:.2f} reached the flag cutoff {c.cutoff_high:.2f}."
        elif outcome == "No Strong Signal":
            reason = (f"The combined value {value:.2f} is below the cutoff {c.cutoff_low:.2f}, and the models agree. "
                      "This does not show that the photo is real.")
        elif not result.quality.suitable_for_decisive:
            why = [plain(n) for n in result.quality.limitations]
            reason = why[0] if why and why[0] == NO_FACE else ("The photo is not good enough for a firm result. "
                                                              + (why[0] if why else ""))
        elif data["agreement"]["status"] == "disagree":
            reason = (f"The three models disagree: their highest and lowest values are {data['agreement']['spread']:.2f} apart, "
                      f"and {c.disagreement_threshold:.2f} or more counts as disagreement. A person should look, or ask for the original.")
        elif data["agreement"]["status"] == "agree":
            reason = f"The combined value {value:.2f} is between the two cutoffs, {c.cutoff_low:.2f} and {c.cutoff_high:.2f}."
        bad = [f"face {f['face']}" for f in others if f["vote"] in ("Signal", "Not checked")]
        if bad and outcome == "No Strong Signal":
            outcome = "Inconclusive"
            reason = f"The largest face gave no strong signal, but {', '.join(bad)} gave a signal or could not be checked. Look at each face."
        return Observation(
            models=models, face={"found": face.suitable_face_detected, "box": box, "count": face.face_count},
            # W08 shows the face-to-background ELA ratio and the blur residual. None means it wasn't measured.
            diagnostics={**d, "ela_mean": d["ela_face_bg_ratio"], "blur_mismatch": d["blur_residual_std"],
                         "signal": d["diagnostic_score"]},
            limitations=[Limitation(text, blocking=not result.quality.suitable_for_decisive)
                         for text in notes],
            plots=plots, elapsed_seconds=round(seconds, 3),
            details={"agreement": data["agreement"], "quality": data["quality"], "other_faces": list(others),
                     "decision": {"outcome": outcome, "reason": reason,
                                  "combined": value}})

    def decide(self, observation):
        """The plugin's own four gates already chose the outcome. Only the strength is added here."""
        d, c = observation["details"]["decision"], self.engine.config
        margin = {"No Strong Signal": c.cutoff_low - d["combined"],
                  "Flag for Review": d["combined"] - c.cutoff_high}.get(d["outcome"])
        strength = "weak" if margin is None else "strong" if margin >= STRONG_MARGIN else "moderate"
        return d["outcome"], d["reason"], d["combined"], strength
