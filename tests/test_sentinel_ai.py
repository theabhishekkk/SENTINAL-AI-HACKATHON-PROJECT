from pathlib import Path
import numpy as np
from PIL import Image

from sentinel_ai import EngineConfig, PluginSpec, SentinelEngine
from sentinel_ai.plugins.base import MockDetectorPlugin


def _make_textured_image(path: Path, size=(512, 512), low_light: bool = False) -> Path:
    rng = np.random.default_rng(42)
    if low_light:
        arr = rng.integers(0, 12, size=(size[1], size[0], 3), dtype=np.uint8)
    else:
        arr = rng.integers(30, 225, size=(size[1], size[0], 3), dtype=np.uint8)
    Image.fromarray(arr, mode="RGB").save(path, format="PNG")
    return path


def _build_mock_engine(scores, fail_flags=None, labels=None, require_face=False):
    cfg = EngineConfig(require_face_for_decisive=require_face)
    fail_flags = fail_flags or [False] * len(scores)
    labels = labels or [None] * len(scores)
    weights = [0.45, 0.35, 0.20][: len(scores)]
    plugins = []
    for i, (sc, fl, lbl) in enumerate(zip(scores, fail_flags, labels)):
        spec = PluginSpec(plugin_id=f"mock_{i}", hf_model_id=f"mock/model-{i}", weight=weights[i], required=True)
        plugins.append(MockDetectorPlugin(spec, cfg, fixed_score=sc, fail_load=fl, custom_id2label=lbl))
    return SentinelEngine(config=cfg, custom_plugins=plugins)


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


def test_missing_face_leads_to_inconclusive_without_center_crop(tmp_path: Path):
    """M07 check: missing face never fakes a center crop and marks regional ELA Unavailable."""
    img = _make_textured_image(tmp_path / "landscape.png")
    engine = _build_mock_engine([0.10, 0.12, 0.11], require_face=True)
    res = engine.analyze(img, artifact_dir=tmp_path / "artifacts")
    assert res.status == "COMPLETED"
    assert res.outcome == "Inconclusive"
    assert res.quality.face.face_detected is False
    assert res.diagnostics.ela_available is False
    assert res.diagnostics.artifacts["face_crop"] is None


def test_model_disagreement_forces_inconclusive(tmp_path: Path):
    """M10 check: spread >= 0.30 must route to Inconclusive."""
    img = _make_textured_image(tmp_path / "sample.png")
    engine = _build_mock_engine([0.85, 0.20, 0.50], require_face=False)
    res = engine.analyze(img)
    assert res.status == "COMPLETED"
    assert res.outcome == "Inconclusive"
    assert res.agreement.status == "disagree"
    assert res.agreement.spread >= 0.30


def test_three_verdict_cutoffs_and_missing_exif_safety(tmp_path: Path):
    """M09 & M10 checks: cutoffs 0.40 & 0.75 work cleanly; missing EXIF never triggers a flag."""
    img = _make_textured_image(tmp_path / "clean.png")

    res_clear = _build_mock_engine([0.15, 0.20, 0.18], require_face=False).analyze(img)
    assert res_clear.outcome == "No Strong Signal"
    assert res_clear.exif.status == "MISSING"
    assert "not verified authenticity" in res_clear.primary_reason.lower()

    res_mid = _build_mock_engine([0.55, 0.58, 0.52], require_face=False).analyze(img)
    assert res_mid.outcome == "Inconclusive"

    res_flag = _build_mock_engine([0.82, 0.85, 0.80], require_face=False).analyze(img)
    assert res_flag.outcome == "Flag for Review"


def test_low_light_image_flagged_as_limitation(tmp_path: Path):
    img = _make_textured_image(tmp_path / "dark.png", low_light=True)
    engine = _build_mock_engine([0.15, 0.18, 0.16], require_face=False)
    res = engine.analyze(img)
    assert res.outcome == "Inconclusive"
    assert any("Low-light" in note for note in res.quality.limitations)
