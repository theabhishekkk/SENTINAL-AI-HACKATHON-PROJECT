from pathlib import Path
import numpy as np
import pytest
from PIL import Image

from sentinel_ai import quality
from sentinel_ai import EngineConfig, PluginSpec, SentinelEngine
from sentinel_ai.config import CheckRule
from sentinel_ai.plugins.base import MockDetectorPlugin


def _make_textured_image(path: Path, size=(512, 512), low_light: bool = False) -> Path:
    rng = np.random.default_rng(42)
    if low_light:
        arr = rng.integers(0, 12, size=(size[1], size[0], 3), dtype=np.uint8)
    else:
        arr = rng.integers(30, 225, size=(size[1], size[0], 3), dtype=np.uint8)
    Image.fromarray(arr, mode="RGB").save(path, format="PNG")
    return path


def _build_mock_engine(scores, fail_flags=None, labels=None, tasks=("origin", "origin", "face"), **config):
    cfg = EngineConfig(**config)
    fail_flags = fail_flags or [False] * len(scores)
    labels = labels or [None] * len(scores)
    plugins = []
    for i, (sc, fl, lbl) in enumerate(zip(scores, fail_flags, labels)):
        spec = PluginSpec(plugin_id=f"mock_{i}", hf_model_id=f"mock/model-{i}", task=tasks[i])
        plugins.append(MockDetectorPlugin(spec, cfg, fixed_score=sc, fail_load=fl, custom_id2label=lbl))
    return SentinelEngine(config=cfg, custom_plugins=plugins)


def _face(monkeypatch, *boxes):
    monkeypatch.setattr(quality, "find_faces", lambda image, config: (list(boxes), "test"))


def test_empty_and_corrupt_files_rejected(tmp_path: Path):
    engine = _build_mock_engine([0.1, 0.1, 0.1])

    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    res_empty = engine.analyze(empty)
    assert res_empty.status == "REJECTED_INPUT"
    assert res_empty.outcome is None

    corrupt = tmp_path / "corrupt.jpg"
    corrupt.write_bytes(b"not-a-real-jpeg-stream")
    res_corrupt = engine.analyze(corrupt)
    assert res_corrupt.status == "REJECTED_INPUT"
    assert res_corrupt.intake.sha256 is not None


def test_all_models_unavailable_never_looks_safe(tmp_path: Path):
    """Fixes critical gap: 0 loaded models must NOT return 'No Strong Signal'."""
    img = _make_textured_image(tmp_path / "sample.png")
    engine = _build_mock_engine([0.0, 0.0, 0.0], fail_flags=[True, True, True])
    res = engine.analyze(img)
    assert res.status == "TECHNICAL_FAILURE"
    assert res.retryable is True
    assert res.outcome is None
    assert res.screening_score is None


def test_unknown_model_label_rejected(tmp_path: Path):
    """M08 check: unknown output class labels must halt screening, not invent predictions."""
    img = _make_textured_image(tmp_path / "sample.png")
    engine = _build_mock_engine(
        [0.8, 0.8, 0.8],
        labels=[{0: "Cat", 1: "Dog"}, None, None],
    )
    res = engine.analyze(img)
    assert res.status == "TECHNICAL_FAILURE"
    assert res.outcome is None
    assert res.models[0].status == "invalid_labels"


def test_missing_face_skips_only_the_face_check(tmp_path: Path):
    """A landscape can still be judged as a whole photo. No centre crop is invented."""
    img = _make_textured_image(tmp_path / "landscape.png")
    res = _build_mock_engine([0.10, 0.12, 0.99]).analyze(img, artifact_dir=tmp_path / "artifacts")
    assert res.outcome == "No Strong Signal"
    assert {c.task: c.finding for c in res.checks} == {"origin": "low", "face": "not_checked", "edit": "not_checked"}
    assert any(n.startswith("Not checked: Face swap") for n in res.uncertainty_notes)
    assert res.models[2].status == "not_applicable" and res.models[2].score is None
    assert res.diagnostics.ela_available is False and res.diagnostics.artifacts["face_crop"] is None
    assert _build_mock_engine([0.95, 0.95, 0.0]).analyze(img).outcome == "Flag for Review"


def test_one_signal_is_never_diluted_by_another_check(tmp_path: Path, monkeypatch):
    """The audit's main finding: a clear face-swap signal must not be averaged away by whole-photo models."""
    _face(monkeypatch, (20, 20, 200, 200))
    img = _make_textured_image(tmp_path / "sample.png")
    res = _build_mock_engine([0.02, 0.02, 0.97]).analyze(img)
    assert (res.outcome, res.deciding_check, res.screening_score) == ("Flag for Review", "face", 0.97)
    res = _build_mock_engine([0.97, 0.97, 0.02]).analyze(img)
    assert (res.outcome, res.deciding_check) == ("Flag for Review", "origin")
    assert _build_mock_engine([0.02, 0.02, 0.02]).analyze(img).outcome == "No Strong Signal"


@pytest.mark.parametrize("scores", [(0.95, 0.05), (0.05, 0.95)])
def test_either_of_two_models_for_one_question_is_enough(tmp_path: Path, scores):
    """They miss different fakes, so a clear value from one is not averaged away by the other."""
    res = _build_mock_engine(list(scores)).analyze(_make_textured_image(tmp_path / "a.png"))
    assert (res.outcome, res.screening_score) == ("Flag for Review", 0.95)
    assert "0.95" in res.primary_reason and "0.05" in res.primary_reason


def test_every_suitable_face_is_checked_and_the_highest_counts(tmp_path: Path, monkeypatch):
    _face(monkeypatch, (0, 0, 200, 200), (300, 300, 100, 100), (450, 450, 20, 20))
    engine = _build_mock_engine([0.02, 0.02, 0.02])
    engine.plugins[2].score_single_image = lambda im: ((0.95 if im.width < 200 else 0.05), {})
    res = engine.analyze(_make_textured_image(tmp_path / "group.png"))
    assert res.outcome == "Flag for Review" and res.models[2].face_scores == [0.05, 0.95]
    engine.plugins[2].score_single_image = lambda im: (0.05, {})
    clean = engine.analyze(tmp_path / "group.png")
    assert clean.outcome == "No Strong Signal" and "Not checked: 1 of 3 faces" in clean.primary_reason
    assert "face 2 of 2" in res.primary_reason and "Not checked, too small or too many: 1" in res.quality.face.note


def test_a_failed_required_model_is_never_an_outcome(tmp_path: Path):
    """Even with a strong signal elsewhere, an incomplete run is a failure, not Inconclusive and not a flag."""
    res = _build_mock_engine([0.95, 0.95, 0.1], fail_flags=[False, True, False]).analyze(_make_textured_image(tmp_path / "a.png"))
    assert (res.status, res.outcome, res.retryable) == ("TECHNICAL_FAILURE", None, True)


@pytest.mark.parametrize("score,outcome", [(0.399, "No Strong Signal"), (0.40, "Inconclusive"), (0.649, "Inconclusive"), (0.65, "Flag for Review")])
def test_cutoffs_and_missing_exif_safety(tmp_path: Path, score, outcome):
    rules = {"origin": CheckRule("origin", "AI-made photo", "Was the whole photo made by AI?", 0.65, 0.40, "")}
    res = _build_mock_engine([score, score], rules=rules).analyze(_make_textured_image(tmp_path / "clean.png"))
    assert res.outcome == outcome and res.exif.status == "MISSING"
    if outcome == "No Strong Signal":
        assert "not verified authenticity" in res.primary_reason


def test_default_engine_needs_no_pytorch():
    import subprocess
    import sys
    code = "import sys; from sentinel_ai import SentinelEngine; SentinelEngine(); print('torch' in sys.modules or 'transformers' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          cwd=Path(__file__).resolve().parents[1]).stdout.strip() == "False"


def test_low_light_image_flagged_as_limitation(tmp_path: Path):
    img = _make_textured_image(tmp_path / "dark.png", low_light=True)
    engine = _build_mock_engine([0.15, 0.18, 0.16])
    res = engine.analyze(img)
    assert res.outcome == "Inconclusive"
    assert any("Low-light" in note for note in res.quality.limitations)
