"""The real screening engine: runs the team's sentinel_ai plugin and maps its result into an Observation."""
import io
import re
import tempfile
import threading
import time
from pathlib import Path

from PIL import Image

from .screening import Limitation, Observation, ScreeningEngine, ScreeningRejected, ScreeningUnavailable

NAMES = {"smaug_origin": "Smaug AI image detector", "commfor_frontier": "Community Forensics ViT",
         "gend_face": "GenD face-swap detector", "trufor_edit": "TruFor edit finder"}
STAGES = {"preprocess": "Preprocess", "metadata": "Metadata", "quality": "Quality", "face": "Face",
          "ai_models": "AI models", "forensics": "Forensics", "decision": "Decision"}
FINDINGS = {"signal": "Signal", "low": "Low signal", "unclear": "Uncertain", "not_checked": "Not checked"}
PLOTS = {"ela": "ela", "blur_residual": "noise", "fft": "fft", "edit_map": "edit_map"}
HEAVY = "It looks heavily compressed, as forwarded photos often are, and that can mislead the models. Ask for the original file."
NO_FACE = "No face was found, so the face swap check did not run. The other checks still count."


class PluginEngine(ScreeningEngine):
    name = "sentinel_ai"
    version = "0.2.0"

    def __init__(self, engine=None):
        if engine is None:
            from sentinel_ai import EngineConfig, SentinelEngine
            engine = SentinelEngine(EngineConfig(local_files_only=True))
        self.engine = engine
        rules = engine.config.rules
        self.models = tuple((p.spec.hf_model_id, NAMES.get(p.spec.plugin_id, p.spec.plugin_id), rules[p.spec.task].question)
                            for p in engine.plugins)
        self._lock = threading.Lock()

    def settings(self):
        return {"engine": self.name, "version": self.version, "device": self.engine.device,
                "models": [{"model": p.spec.hf_model_id, "revision": p.spec.revision, "check": p.spec.task}
                           for p in self.engine.plugins],
                **self.engine._config_snapshot()}

    def thresholds(self):
        return {"checks": {task: {"name": r.name, "signal_at_or_above": r.flag_at, "low_below": r.clear_below}
                           for task, r in self.engine.config.rules.items()}}

    def available(self):
        return all(p.is_loaded for p in self.engine.plugins if p.spec.required)

    def model_states(self):
        return {p.spec.hf_model_id: "Loaded on this machine" if p.is_loaded else ("Not available: could not load" if p.spec.required
                                        else "Optional, not available: its check is skipped")
                for p in self.engine.plugins}

    def self_test(self):
        """Load each model once, then run a built-in image through it and through the face detector.
        An optional model that fails is reported, but it never stops screening: its check reads "Not checked"."""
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
                    if plugin.spec.required:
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
        return self._observation(result, data, plots, original, working_path, time.perf_counter() - start)

    def _faces(self, original, result, plots):
        """One small picture and value per checked face. Face 1 is the largest."""
        from sentinel_ai.quality import crop_face, prepare_working_copy
        rule = self.engine.config.rules["face"]
        scores = next((c.face_scores for c in result.checks if c.task == "face"), [])
        with Image.open(io.BytesIO(original)) as source:
            photo, _ = prepare_working_copy(source)
        out = []
        for n, box in enumerate(result.quality.face.checked_boxes, start=1):
            crop = crop_face(photo, box)
            crop.thumbnail((240, 240))
            png = io.BytesIO()
            crop.save(png, "PNG")
            plots["face" if n == 1 else f"face_{n}"] = png.getvalue()
            value = scores[n - 1] if n <= len(scores) else None
            out.append({"face": n, "value": value, "vote": "Not checked" if value is None else "Signal" if value >= rule.flag_at
                        else "Low signal" if value < rule.clear_below else "Uncertain"})
        return out

    def _observation(self, result, data, plots, original, working_path, seconds):
        plugins = {p.spec.plugin_id: p.spec for p in self.engine.plugins}
        rules = self.engine.config.rules
        models = []
        for m in result.models:
            rule = rules[m.task]
            vote = ("Not checked" if m.score is None else "Signal" if m.score >= rule.flag_at
                    else "Low signal" if m.score < rule.clear_below else "Uncertain")
            models.append({"model": m.model_version, "revision": plugins[m.plugin_id].revision, "check": rule.name,
                           "name": NAMES.get(m.plugin_id, m.plugin_id), "score": m.score, "vote": vote, "status": m.status})
        face, box = result.quality.face, None
        if face.suitable_face_detected:
            with Image.open(working_path) as working:             # the box is saved in working copy pixels
                scale = working.width / result.quality.width
            x, y, w, h = face.selected_bbox
            box = [round(v * scale) for v in (x, y, x + w, y + h)]
        faces = self._faces(original, result, plots)
        plain = lambda n: (HEAVY if n.startswith("Heavy recompression suspected") else
                           NO_FACE if n.startswith("No face detected.") else n)
        notes = [plain(n) for n in result.uncertainty_notes]
        if face.face_count > 1:
            notes.append(face.note)
        checks = [{**c, "finding_text": FINDINGS[c["finding"]], "detail": plain(c["detail"])} for c in data["checks"]]
        d = data["diagnostics"]
        return Observation(
            models=models, face={"found": face.suitable_face_detected, "box": box, "count": face.face_count},
            # W08 shows the face-to-background ELA ratio and the blur residual. None means it wasn't measured.
            diagnostics={**d, "ela_mean": d["ela_face_bg_ratio"], "blur_mismatch": d["blur_residual_std"],
                         "signal": d["diagnostic_score"]},
            limitations=[Limitation(text, blocking=result.quality.heavily_compressed or not result.quality.suitable_for_decisive)
                         for text in dict.fromkeys(notes)],
            plots=plots, elapsed_seconds=round(seconds, 3),
            details={"checks": checks, "faces": faces, "quality": data["quality"],
                     "decision": {"outcome": result.outcome, "reason": result.primary_reason,
                                  "check": result.deciding_check, "value": result.screening_score}})

    def decide(self, observation):
        """The engine's own rules already chose the outcome. Only the strength is added here. The value is that of the
        one check that decided; values of different checks are never combined."""
        d, rules = observation["details"]["decision"], self.engine.config.rules
        ran = [c for c in observation["details"]["checks"] if c["score"] is not None]
        # P4-C2: strong is at least halfway from the cutoff to the end of that check's scale, nearer is moderate
        strong = {"No Strong Signal": lambda: all(c["score"] <= rules[c["task"]].clear_below / 2 for c in ran),
                  "Flag for Review": lambda: d["value"] >= (1 + rules[d["check"]].flag_at) / 2}.get(d["outcome"])
        strength = "weak" if strong is None else "strong" if strong() else "moderate"
        return d["outcome"], d["reason"], d["value"], strength
