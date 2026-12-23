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
    config = EngineConfig()
    return SentinelEngine(config, custom_plugins=[
        MockDetectorPlugin(PluginSpec(f"mock_{i}", f"mock/model-{i}", task=task), config, score, fail)
        for i, (score, task) in enumerate(zip(scores, ("origin", "origin", "face")))])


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
    ((0.97, 0.97, 0.97), "Flag for Review", "strong"),
    ((0.10, 0.10, 0.10), "No Strong Signal", "strong"),
    ((0.36, 0.36, 0.36), "No Strong Signal", "moderate"),
    ((0.60, 0.60, 0.60), "Inconclusive", "weak"),
    ((0.97, 0.97, 0.10), "Flag for Review", "strong"),       # no face, so the third model has nothing to check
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
    assert report["thresholds"]["checks"]["origin"]["signal_at_or_above"] == EngineConfig().rules["origin"].flag_at
    assert "Was the whole photo made by AI?" in page and "Combined" not in page and "Not checked: Face swap" in page
    printed = client.get(f"/cases/{case}/report/print").text
    assert "Was a face swapped or altered?" in printed and "Combined" not in printed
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
    assert backend.outcome_of(evidence)["combined"] == 0.85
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
        assert result.outcome == "Inconclusive" and "Heavy compression" in result.primary_reason
        assert ("still gave a signal" in result.primary_reason) == (scores[0] > 0.9)


def test_very_large_image_is_rejected():
    output = BytesIO()
    Image.new("L", (15000, 15000)).save(output, "PNG")
    result = make_engine().analyze(output.getvalue())
    assert result.status == "REJECTED_INPUT" and "64 MP" in result.intake.errors[0]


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
    run_first, run_last = first.predict, engine.plugins[2].predict

    def cancel_after_first(*args, **kwargs):
        if not asked:
            asked.append(1)
            backend.cancel_analysis(case)
        return run_first(*args, **kwargs)
    first.predict = cancel_after_first
    engine.plugins[2].predict = lambda *a, **k: last.append(1) or run_last(*a, **k)
    assert backend.run_next()
    row = backend.evidence(evidence)
    assert row["queue_status"] == "removed" and not backend.outcome_of(evidence) and not last
    backend.start_analysis(case)
    assert backend.run_next() and backend.evidence(evidence)["queue_status"] == "screened"
    assert backend.stage_note(evidence) == "" or "models" not in backend.stage_note(evidence)


def test_a_result_saved_by_the_first_version_still_opens(tmp_path):
    """Old observations have three views, weights and an agreement, and no separate checks."""
    backend, client, case, evidence = screened(tmp_path, make_engine((0.1, 0.1, 0.1)), picture())
    data = json.loads(backend.conn.execute("SELECT data_json FROM observations").fetchone()[0])
    data["models"] = [{"model": "old/one", "revision": "abc", "name": "Old model", "weight": 0.4, "score": 0.61, "vote": "Uncertain",
                       "status": "ok", "views": {"Full": 0.6, "Face": None, "Mirrored": 0.63}}]
    data["details"] = {"agreement": {"status": "disagree", "spread": 0.4, "threshold": 0.3}, "quality": data["details"]["quality"],
                       "other_faces": [{"face": 2, "value": 0.8, "vote": "Signal", "scores": []}],
                       "decision": {"outcome": "Inconclusive", "reason": "x", "combined": 0.61}}
    del data["details"]["quality"]["heavily_compressed"]
    backend.conn.execute("UPDATE observations SET data_json = ?", (json.dumps(data),))
    page = client.get(f"/cases/{case}/review").text
    assert "Old model" in page and "Mirror" in page and "Other faces in this photo" in page
    assert "Old model" in client.get(f"/cases/{case}/report/print").text


def test_the_same_file_in_another_case_is_pointed_out(tmp_path):
    backend, client, case, evidence = screened(tmp_path, make_engine((0.1, 0.1, 0.1)), picture())
    other = backend.create_case("Second")
    twin = backend.confirm(other, [backend.stage_file(other, "b.png", picture())["staging_id"]])[0][0]
    assert [x["id"] for x in backend.exam(twin, other)["same_file"]] == [evidence]
    backend.run_next()
    page = client.get(f"/cases/{other}/review").text
    assert "The same file is in another case" in page and f"{case} / EV-001" in page


def test_an_optional_model_that_fails_never_stops_screening(tmp_path):
    engine = make_engine((0.1, 0.1, 0.1))
    engine.plugins.append(MockDetectorPlugin(PluginSpec("trufor_edit", "grip-unina/TruFor", task="edit", required=False),
                                             engine.config, 0.99, fail_load=True))
    backend, client, case, evidence = screened(tmp_path, engine, picture())
    assert backend.outcome_of(evidence)["outcome"] == "No Strong Signal"
    assert "not installed or could not run on this computer" in client.get(f"/cases/{case}/review").text
    settings = client.get("/settings").text
    assert "Optional, not available" in settings and "https://github.com/grip-unina/TruFor" in settings


def test_the_edit_finder_setting_is_saved_with_the_result():
    """The setting decides, not whether a file happens to exist."""
    for plugins in (EngineConfig().enabled_plugins, ["smaug_origin", "commfor_frontier", "gend_face"]):
        engine = SentinelEngine(EngineConfig(enabled_plugins=plugins))
        assert engine._config_snapshot()["enabled_plugins"] == plugins


def test_cancel_stops_between_faces(monkeypatch):
    from sentinel_ai import quality
    monkeypatch.setattr(quality, "find_faces", lambda image, config: ([(0, 0, 100, 100)] * 4, "test"))
    engine, seen = make_engine((0.1, 0.1, 0.1)), []

    class Stop(BaseException):
        pass

    def on_stage(stage, state, detail):
        if "face 2 of 4" in detail:
            raise Stop
    engine.plugins[2].score_single_image = lambda image: seen.append(1) or (0.1, {})
    with pytest.raises(Stop):
        engine.analyze(picture(), on_stage=on_stage)
    assert len(seen) == 1


def test_a_50_megapixel_phone_photo_is_accepted_and_the_working_copy_is_smaller():
    output = BytesIO()
    Image.open(BytesIO(picture())).resize((8160, 6120)).save(output, "JPEG", quality=85)
    result = make_engine((0.1, 0.1, 0.1)).analyze(output.getvalue())
    assert result.status == "COMPLETED" and result.intake.width == 8160
    assert result.quality.width * result.quality.height <= 24_000_000
    assert abs(result.quality.width / result.quality.height - 8160 / 6120) < 0.001
