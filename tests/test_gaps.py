"""The forensic gaps board: file history, pixel checks, scene checklist, second review, copies, kept reports."""
import json
import sqlite3
import sys
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter
from PIL.PngImagePlugin import PngInfo

sys.path.append(str(Path(__file__).resolve().parents[1] / "wireframe-prototype"))

from sentinel import file_checks, pixel_checks  # noqa: E402
from sentinel.exam import CHECKLIST  # noqa: E402
from sentinel.plugin_engine import PluginEngine  # noqa: E402
from sentinel.service import Invalid  # noqa: E402
from sentinel.web import create_app  # noqa: E402
from sentinel_ai import EngineConfig, PluginSpec, SentinelEngine  # noqa: E402
from sentinel_ai.evaluate import make_variants, run_eval  # noqa: E402
from sentinel_ai.plugins.base import MockDetectorPlugin  # noqa: E402


def scene(seed=1, size=(640, 480), shapes=60):
    """A made-up picture with shapes, shading and grain, closer to a photo than plain noise."""
    rng = np.random.default_rng(seed)
    base = Image.fromarray(rng.integers(0, 255, (12, 16, 3), dtype=np.uint8)).resize(size, Image.BICUBIC)
    draw = ImageDraw.Draw(base)
    for _ in range(shapes):
        x, y, r = int(rng.integers(0, size[0])), int(rng.integers(0, size[1])), int(rng.integers(5, 40))
        draw.ellipse((x, y, x + r, y + r), fill=tuple(int(v) for v in rng.integers(0, 255, 3)))
    pixels = np.asarray(base.filter(ImageFilter.GaussianBlur(0.8)), np.float32) + rng.normal(0, 3, (size[1], size[0], 3))
    return Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8))


def encode(image, fmt="JPEG", **options):
    out = BytesIO()
    image.save(out, fmt, **options)
    return out.getvalue()


def states(raw, name="a.jpg"):
    return {f["id"]: f for f in file_checks.inspect(raw, name)[0]["findings"]}


def engine(scores=(0.1, 0.1, 0.1), **config):
    config = EngineConfig(**config)
    return SentinelEngine(config, custom_plugins=[MockDetectorPlugin(PluginSpec(f"mock_{i}", f"mock/model-{i}", task=t), config, s, False)
                                                  for i, (s, t) in enumerate(zip(scores, ("origin", "origin", "face")))])


@pytest.fixture
def lab(tmp_path):
    app = create_app(tmp_path, engine=PluginEngine(engine()), start_worker=False)
    backend = app.extensions["sentinel"]

    def add(case, *files):
        ids = backend.confirm(case, [backend.stage_file(case, n, raw)["staging_id"] for n, raw in files])[0]
        while backend.run_next():
            pass
        return ids
    return backend, app.test_client(), backend.create_case("Gaps"), add


# ------------------------------------------------------------------ file history

def test_plain_file_has_no_points_either_way():
    found = states(encode(scene(), quality=88))
    assert not any(f["points"] for f in found.values())
    assert "quality 88" in found["jpeg"]["text"] and found["structure"]["state"] == "none"


def test_renamed_file_and_hidden_data_are_noticed():
    raw = encode(scene())
    assert states(raw, "a.png")["format"]["state"] == "look"
    assert "ZIP" in states(raw + b"PK\x03\x04" + b"x" * 50)["structure"]["text"]
    assert states(encode(scene(), "PNG") + b"secret", "a.png")["structure"]["state"] == "look"
    assert states(encode(scene(), "WEBP") + b"secret", "a.webp")["structure"]["state"] == "look"
    assert states(encode(scene(), "WEBP"), "a.webp")["structure"]["state"] == "none"


def with_thumbnail(photo, thumb):
    import struct
    small = encode(thumb.resize((160, 120)), quality=80)
    entries = struct.pack("<H", 0) + struct.pack("<I", 14)
    ifd1 = struct.pack("<H", 2) + struct.pack("<HHII", 513, 4, 1, 44) + struct.pack("<HHII", 514, 4, 1, len(small)) + struct.pack("<I", 0)
    tiff = b"II*\0" + struct.pack("<I", 8) + entries + ifd1
    return encode(photo, exif=b"Exif\0\0" + tiff + small)


def test_thumbnail_is_compared_with_the_photo():
    same, other = states(with_thumbnail(scene(1), scene(1))), states(with_thumbnail(scene(1), scene(2)))
    assert same["thumbnail"]["state"] == "info" and other["thumbnail"]["state"] == "look"
    assert other["thumbnail"]["points"] == "altered"


XMP = """<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description
 xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/" xmlns:stEvt="http://ns.adobe.com/xap/1.0/sType/ResourceEvent#"
 xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" xmp:CreatorTool="Adobe Photoshop 26.0"
 Iptc4xmpExt:DigitalSourceType="http://cv.iptc.org/newscodes/digitalsourcetype/compositeWithTrainedAlgorithmicMedia"><xmpMM:History><rdf:Seq>
 <rdf:li stEvt:action="saved" stEvt:softwareAgent="Adobe Photoshop 26.0" stEvt:when="2026-12-01T10:00:00"/></rdf:Seq></xmpMM:History>
 </rdf:Description></rdf:RDF></x:xmpmeta>"""


def test_edit_history_and_ai_labels_are_read():
    found = states(encode(scene(), xmp=XMP.encode()))
    assert "saved with Adobe Photoshop" in found["edits"]["text"]
    assert "composite that includes AI-made parts" in found["ai_label"]["text"]
    notes = PngInfo()
    notes.add_text("parameters", "a man\nNegative prompt: hat\nSteps: 20, Sampler: Euler")
    assert "Stable Diffusion" in states(encode(scene(), "PNG", pnginfo=notes), "a.png")["ai_label"]["text"]


def test_xmp_with_entities_is_refused():
    assert file_checks.parse_xmp(b'<!DOCTYPE a [<!ENTITY b "c">]>' + XMP.encode()) is None


def test_content_credentials_are_reported_as_unverified():
    raw = encode(scene())
    box = b"JP\0\1\0\0\0\1" + b"\0\0\0\x20jumbc2pa claim_generator OpenAI trainedAlgorithmicMedia"
    raw = raw[:2] + b"\xff\xeb" + (len(box) + 2).to_bytes(2, "big") + box + raw[2:]
    text = states(raw)["c2pa"]["text"]
    assert "does not verify the signature" in text and "OpenAI" in text


def test_camera_size_mismatch_and_settings():
    exif = Image.Exif()
    exif[271], exif[272] = "Maker", "Phone 1"
    exif.get_ifd(34665).update({33434: 0.01, 33437: 1.8, 34855: 100, 40962: 4000, 40963: 3000})
    result = file_checks.inspect(encode(scene(), exif=exif), "a.jpg")[0]
    found = {f["id"]: f for f in result["findings"]}
    assert "1/100 s" in found["camera"]["text"] and "4000 × 3000" in found["resized"]["text"]
    assert file_checks.source_fit("Straight from a camera or phone", {"format": "JPEG"})[0] == "look"


@pytest.mark.parametrize("fmt,ext", [("JPEG", "jpg"), ("PNG", "png"), ("WEBP", "webp")])
def test_damaged_metadata_never_breaks_the_checks(fmt, ext):
    raw = encode(scene(size=(320, 240)), fmt)
    rng = np.random.default_rng(5)
    for _ in range(40):
        broken = bytearray(raw)
        for i in rng.integers(4, min(len(raw), 700), 4):
            broken[i] = int(rng.integers(0, 256))
        file_checks.container(bytes(broken), fmt)          # must end and must not raise


# ------------------------------------------------------------------ pixel checks

def test_a_cloned_area_is_found_and_an_ordinary_picture_is_not_flagged():
    image = scene(4, (900, 700), shapes=900)
    assert pixel_checks.copied_areas(np.asarray(image))[1] is None
    image.paste(image.crop((100, 100, 330, 330)), (600, 420))
    points, overlay = pixel_checks.copied_areas(np.asarray(image))
    assert points >= pixel_checks.COPIED_POINTS and overlay.startswith(b"\x89PNG")


def test_second_jpeg_save_is_noticed():
    image = scene(4, (900, 700))
    once = encode(image, quality=90)
    twice = encode(Image.open(BytesIO(encode(image, quality=60))), quality=90)
    assert pixel_checks.saved_twice(once) < pixel_checks.RESAVED <= pixel_checks.saved_twice(twice)


def test_a_payment_slip_is_called_a_document():
    slip = Image.new("RGB", (700, 1200), "white")
    for y in range(40, 1150, 40):
        ImageDraw.Draw(slip).text((40, y), "Paid to Example Store  Rs 4,500.00", fill="black", font_size=22)
    kinds = lambda im: {f["id"] for f in pixel_checks.inspect(encode(im, "PNG"))[0]["findings"]}
    assert "graphic" in kinds(slip) and "graphic" not in kinds(scene())


# ------------------------------------------------------------------ the examination in the app

def test_checks_do_not_change_the_outcome_and_are_shown(lab):
    backend, client, case, add = lab
    clean, edited = add(case, ("a.jpg", encode(scene(1), quality=92)), ("b.jpg", encode(scene(2), quality=92, xmp=XMP.encode())))
    assert backend.outcome_of(clean)["outcome"] == backend.outcome_of(edited)["outcome"] == "No Strong Signal"
    page = client.get(f"/cases/{case}/review?e={edited}").text
    assert "Evidence for and against" in page and "Adobe Photoshop" in page and "/ 100" not in page
    assert client.get(f"/evidence/{edited}/plot/noise_map").status_code == 200


def test_values_are_printed_when_screening_ends(lab, capsys):
    _, _, case, add = lab
    add(case, ("photo_\u0939.jpg", encode(scene(), quality=92)), ("small.png", encode(scene(size=(64, 64)), "PNG")))
    text = capsys.readouterr().out
    for part in (f"SCREENING RESULT  {case} / EV-001", "No Strong Signal", "mock_0", "0.1000", "JPEG tables", "sharpness",
                 f"SCREENING FAILED  {case} / EV-002"):
        assert part in text


def test_question_checklist_and_second_review(lab):
    backend, client, case, add = lab
    eid = add(case, ("a.jpg", encode(scene(), quality=92)))[0]
    post = lambda path, **data: client.post(path, json=data)
    assert post(f"/api/cases/{case}/question", question=" ").status_code == 400
    assert post(f"/api/cases/{case}/question", question="Was the face replaced?").status_code == 200
    url = f"/api/evidence/{eid}/"
    assert post(url + "review", reviewer="B", verdict="Agree").status_code == 400          # nothing to review yet
    assert post(url + "checklist", answers={"light": {"answer": "Maybe"}}).status_code == 400
    assert post(url + "checklist", source="Screenshot", answers={"light": {"answer": "No", "note": "two <b>suns</b>"},
                                                                  "scale": {"answer": "Yes"}, "staged": {"answer": "Not sure"}}).status_code == 200
    points = backend.exam(eid, case)["points"]
    assert any("two <b>suns" in p["text"] for p in points["altered"]) and any("Perspective" in p["text"] for p in points["authentic"])
    assert any("Staged" in p["text"] for p in points["check"])
    backend.decide(eid, "Refer for examination", "shadows")
    assert post(url + "review", reviewer=" demo  INVESTIGATOR ", verdict="Agree").status_code == 400
    assert post(url + "review", reviewer="Second Person", verdict="Disagree").status_code == 400   # needs a reason
    assert post(url + "review", reviewer="Second Person", verdict="Disagree", note="One light, one mirror").status_code == 200
    assert backend.review(eid, case)["current"]
    page = client.get(f"/cases/{case}/report/print").text
    for text in ("Was the face replaced?", "Second Person", "Demo Investigator", "two &lt;b&gt;suns", "shadows", "Not done yet"):
        assert text in page
    backend.decide(eid, "No Further Action")
    assert not backend.review(eid, case)["current"]
    with pytest.raises(sqlite3.DatabaseError):
        backend.conn.execute("UPDATE exam_records SET actor = 'x'")


def test_final_reports_are_kept_and_a_closed_case_is_read_only(lab):
    backend, client, case, add = lab
    eid = add(case, ("a.jpg", encode(scene(), quality=92)))[0]
    backend.decide(eid, "No Further Action", "first")
    backend.close(case, "No Further Action")
    first = client.get(f"/api/cases/{case}/report/versions/1").text
    for call in (lambda: backend.save_question(case, "x"), lambda: backend.save_checklist(eid, case, "Screenshot", {})):
        with pytest.raises(Invalid):
            call()
    backend.reopen(case, "continue", True, case)
    backend.decide(eid, "Refer for examination", "second")
    backend.close(case, "Refer for examination")
    assert client.get(f"/api/cases/{case}/report/versions/1").text == first and '"first"' in first
    assert json.loads(client.get(f"/api/cases/{case}/report/versions/2").text)["case"]["final_decision"] == "Refer for examination"
    assert client.get(f"/api/cases/{case}/report/versions/3").status_code == 404
    backend.reopen(case, "child", True, case)
    child = backend.children(case)[0]
    assert client.get(f"/cases/{child}/review?e={eid}").status_code == 200


def test_copies_are_suggested_and_results_stay(lab):
    backend, client, case, add = lab
    photo = scene(7, (1200, 900))
    a, b, c = add(case, ("a.jpg", encode(photo, quality=95)), ("b.jpg", encode(photo.resize((800, 600)), quality=60)),
                  ("c.jpg", encode(scene(8, (1200, 900)), quality=95)))
    before = dict(backend.outcome_of(b))
    assert [x["id"] for x in backend.similar_images(a, case)] == [b] and backend.similar_images(c, case) == []
    assert client.post(f"/api/evidence/{a}/copy", json={"other": b, "answer": "Same photo"}).status_code == 200
    assert backend.similar_images(b, case)[0]["answer"]["answer"] == "Same photo"
    assert dict(backend.outcome_of(b)) == before
    assert client.get(f"/evidence/{a}/difference/{b}").data.startswith(b"\x89PNG")
    other = backend.create_case("Other")
    d = add(other, ("d.jpg", encode(photo, quality=94)))[0]
    assert client.get(f"/evidence/{a}/difference/{d}").status_code == 404            # never across cases
    for e in (a, b, c):
        backend.decide(e, "No Further Action")
    backend.close(case, "No Further Action")
    backend.delete_case(case, True, case)
    for table in ("exam_records", "file_checks", "final_reports"):
        column = "evidence_id" if table == "file_checks" else "case_id"
        assert not backend.conn.execute(f"SELECT 1 FROM {table} WHERE {column} LIKE ?", (case + "%",)).fetchone()


def test_images_from_an_older_version_are_checked_when_opened(lab):
    backend, client, case, add = lab
    eid = add(case, ("a.jpg", encode(scene(), quality=92)))[0]
    for table in ("exam_records", "file_checks", "final_reports"):
        backend.conn.execute(f"DROP TABLE {table}")
    from sentinel import db
    db.init(backend.db_path)
    assert "JPEG tables" in client.get(f"/cases/{case}/review?e={eid}").text
    assert backend.conn.execute("SELECT 1 FROM file_checks").fetchone()


def test_a_signal_on_another_face_flags_the_photo(tmp_path, monkeypatch):
    import sentinel_ai.quality as quality
    monkeypatch.setattr(quality, "find_faces", lambda image, config: (
        [(20, 20, 200, 200), (400, 40, 120, 120), (300, 300, 20, 20)] if image.width > 600 else [], "test"))

    class SeesSmallFace(MockDetectorPlugin):
        def score_single_image(self, image):
            return (0.95 if image.width < 200 else 0.05), {}
    plugin = engine()
    plugin.plugins = [SeesSmallFace(p.spec, plugin.config) for p in plugin.plugins]
    app = create_app(tmp_path, engine=PluginEngine(plugin), start_worker=False)
    backend = app.extensions["sentinel"]
    case = backend.create_case("Group")
    eid = backend.confirm(case, [backend.stage_file(case, "a.jpg", encode(scene(), quality=95))["staging_id"]])[0][0]
    backend.run_next()
    assert backend.outcome_of(eid)["outcome"] == "Flag for Review" and "face 2" in backend.outcome_of(eid)["reason"]
    page = app.test_client().get(f"/cases/{case}/review").text
    assert "Faces checked" in page and "/plot/face_2" in page and "Not checked, too small or too many: 1" in page


# ------------------------------------------------------------------ accuracy test

def test_accuracy_script_counts_errors_per_group(tmp_path):
    rows = []
    for i, truth in enumerate(("real", "fake")):
        path = tmp_path / f"{truth}.jpg"
        path.write_bytes(encode(scene(i), quality=95))
        rows.append({"path": str(path), "ground_truth": truth, "group": "original"})
    rows += make_variants(rows, tmp_path / "variants")
    assert {r["group"] for r in rows} == {"original", "original, messaging copy", "original, screenshot"}
    report = run_eval(rows, "mock", engine=engine((0.9, 0.9, 0.9), heavy_compression_inconclusive=False))
    group = report["by_group"]["original"]
    assert group["false_alarms"] == 1 and group["correct_flags"] == 1 and report["too_small_to_rely_on"]
    assert report["fakes_flagged"] == "3 of 3" and report["real_photos_flagged"] == "3 of 3" and len(report["photos"]) == 6
