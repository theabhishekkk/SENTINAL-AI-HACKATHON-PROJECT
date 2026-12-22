"""The case app (wireframe-prototype) running on the sentinel_ai plugin, with mock models."""
import json
import sys
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.append(str(Path(__file__).resolve().parents[1] / "wireframe-prototype"))

from sentinel.plugin_engine import PluginEngine  # noqa: E402
from sentinel.web import create_app  # noqa: E402
from sentinel_ai import EngineConfig, PluginSpec, SentinelEngine  # noqa: E402
from sentinel_ai.intake import extract_exif_from_bytes  # noqa: E402
from sentinel_ai.plugins.base import MockDetectorPlugin  # noqa: E402
from sentinel_ai.quality import prepare_working_copy  # noqa: E402


def picture(size=(320, 320), fmt="PNG", **options):
    pixels = np.random.default_rng(3).integers(30, 225, (size[1], size[0], 3), dtype=np.uint8)
    output = BytesIO()
    Image.fromarray(pixels).save(output, fmt, **options)
    return output.getvalue()


def make_engine(scores=(0.85, 0.85, 0.85), fail=False):
    config = EngineConfig(require_face_for_decisive=False)
    return SentinelEngine(config, custom_plugins=[
        MockDetectorPlugin(PluginSpec(f"mock_{i}", f"mock/model-{i}", weight), config, score, fail)
        for i, (score, weight) in enumerate(zip(scores, (0.40, 0.35, 0.25)))])


def screened(tmp_path, engine, raw):
    app = create_app(tmp_path, engine=PluginEngine(engine), start_worker=False)
    backend = app.extensions["sentinel"]
    case = backend.create_case("Plugin")
    staged = backend.stage_file(case, "a.png", raw)
    evidence = backend.confirm(case, [staged["staging_id"]])[0][0]
    for _ in range(4):
        if not backend.run_next():
            break
    return backend, app.test_client(), case, evidence


@pytest.mark.parametrize("scores,outcome,strength", [
    ((0.95, 0.95, 0.95), "Flag for Review", "strong"),
    ((0.10, 0.10, 0.10), "No Strong Signal", "strong"),
    ((0.36, 0.36, 0.36), "No Strong Signal", "moderate"),
    ((0.60, 0.60, 0.60), "Inconclusive", "weak"),
    ((0.95, 0.95, 0.60), "Inconclusive", "weak"),
])
def test_plugin_decides_the_outcome(tmp_path, scores, outcome, strength):
    backend, client, case, evidence = screened(tmp_path, make_engine(scores), picture())
    saved = backend.outcome_of(evidence)
    assert (saved["outcome"], saved["strength"]) == (outcome, strength)
    page = client.get(f"/cases/{case}/review").text
    assert outcome in page and "ELA unavailable" not in page and "· unavailable" in page
    for name in ("ela", "noise", "fft"):
        assert client.get(f"/evidence/{evidence}/plot/{name}").data.startswith(b"\x89PNG")
    assert client.get(f"/evidence/{evidence}/plot/face").status_code == 404
    report = json.loads(client.get(f"/api/cases/{case}/report").text)
    assert report["thresholds"]["flag_for_review_at_or_above"] == 0.75
    assert "simulated" not in report["note"]
    assert "simulated" not in client.get("/settings").text
    assert "sample screening results" not in client.get(f"/cases/{case}/report").text


def test_missing_model_keeps_images_queued(tmp_path):
    backend, client, _, evidence = screened(tmp_path, make_engine(fail=True), picture())
    assert backend.evidence(evidence)["queue_status"] == "queued"
    assert "Models: not available" in client.get("/api/status").json["text"]


def test_invalid_score_is_a_failure_not_an_outcome(tmp_path):
    engine = make_engine()
    backend, _, _, evidence = screened(tmp_path / "ok", engine, picture())
    assert backend.outcome_of(evidence)
    result = make_engine((float("nan"), 0.2, 0.2)).analyze(picture())
    assert result.status == "TECHNICAL_FAILURE" and result.outcome is None

    class BreaksLater(MockDetectorPlugin):
        def score_single_image(self, image):
            return (0.2 if image.width == 256 else float("nan")), {}     # the self-test image is 256 px wide

    engine.plugins[0] = BreaksLater(engine.plugins[0].spec, engine.config)
    backend, _, _, evidence = screened(tmp_path / "bad", engine, picture())
    row = backend.evidence(evidence)
    assert row["queue_status"] == "failed" and row["attempts"] == 2 and backend.outcome_of(evidence) is None


def test_rejected_image_fails_once_with_the_reason(tmp_path):
    backend, _, _, evidence = screened(tmp_path, make_engine(), picture((64, 64)))
    row = backend.evidence(evidence)
    assert row["queue_status"] == "failed" and row["attempts"] == 1 and "below minimum" in row["failure"]


def test_heavily_compressed_photo_is_inconclusive():
    for scores in ((0.1, 0.1, 0.1), (0.95, 0.95, 0.95)):
        result = make_engine(scores).analyze(picture(fmt="JPEG", quality=20))
        assert result.outcome == "Inconclusive" and "recompression" in result.primary_reason


def test_very_large_image_is_rejected():
    output = BytesIO()
    Image.new("L", (15000, 15000)).save(output, "PNG")
    result = make_engine().analyze(output.getvalue())
    assert result.status == "REJECTED_INPUT" and "24 MP" in result.intake.errors[0]


def test_capture_time_is_read_and_gps_is_not():
    exif = Image.Exif()
    exif[271] = "Camera"
    exif.get_ifd(34665)[36867] = "2026:12:20 10:00:00"
    exif.get_ifd(34853)[1] = "N"
    report = extract_exif_from_bytes(picture(fmt="JPEG", exif=exif))
    assert report.fields["DateTimeOriginal"] == "2026:12:20 10:00:00"
    assert report.gps_redacted and not any("GPS" in name for name in report.fields)


def test_transparent_pixels_become_white():
    image = Image.new("RGBA", (10, 10), (255, 0, 0, 0))
    assert prepare_working_copy(image)[0].getpixel((5, 5)) == (255, 255, 255)


def test_cancel_stops_the_plugin_between_models(tmp_path):
    """BU-16 on the real pipeline: the stop passes through the plugin's own error handling, and frees its lock."""
    engine = make_engine()
    app = create_app(tmp_path, engine=PluginEngine(engine), start_worker=False)
    backend = app.extensions["sentinel"]
    case = backend.create_case("Cancel")
    evidence = backend.confirm(case, [backend.stage_file(case, "a.png", picture())["staging_id"]])[0][0]
    first, asked, last = engine.plugins[0], [], []
    run_first, run_last = first.predict_with_tta, engine.plugins[2].predict_with_tta

    def cancel_after_first(*args, **kwargs):
        if not asked:
            asked.append(1)
            backend.cancel_analysis(case)
        return run_first(*args, **kwargs)
    first.predict_with_tta = cancel_after_first
    engine.plugins[2].predict_with_tta = lambda *a, **k: last.append(1) or run_last(*a, **k)
    assert backend.run_next()
    row = backend.evidence(evidence)
    assert row["queue_status"] == "removed" and not backend.outcome_of(evidence) and not last
    backend.start_analysis(case)
    assert backend.run_next() and backend.evidence(evidence)["queue_status"] == "screened"
    assert backend.stage_note(evidence) == "" or "models" not in backend.stage_note(evidence)
