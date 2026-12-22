"""End-to-end tests for the local Sentinel Vision backend (P0 to P7) with real image files.

Run: python3 tests/test_backend.py      (or python3 -m pytest tests)
"""
import io
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sentinel import outcome  # noqa: E402
from sentinel.screening import Limitation, Observation, ScreeningEngine, ScreeningUnavailable, StubEngine  # noqa: E402
from sentinel.service import Backend  # noqa: E402
from sentinel.web import create_app  # noqa: E402


def image_bytes(color, fmt="JPEG", size=(1600, 1200), exif_software=None):
    img = Image.new("RGB", size, color)
    out = io.BytesIO()
    kwargs = {}
    if exif_software:
        exif = Image.Exif()
        exif[305] = exif_software
        kwargs["exif"] = exif
    img.save(out, fmt, **kwargs)
    return out.getvalue()


def make_app():
    data = tempfile.mkdtemp(prefix="sentinel-test-")
    app = create_app(data, engine=StubEngine(seconds_per_stage=0), start_worker=False)
    return app, app.extensions["sentinel"], app.test_client(), data


def upload(client, cid, name, raw, session="s1"):
    r = client.post(f"/api/cases/{cid}/staging", data={"file": (io.BytesIO(raw), name), "session": session},
                    content_type="multipart/form-data")
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def drain(be):
    while be.run_next():
        pass


def test_brand_assets():
    app, be, c, _ = make_app()
    r = c.get("/favicon.ico")
    assert r.status_code == 200 and r.data[:4] == b"\x00\x00\x01\x00"                 # a real .ico file
    r = c.get("/manifest.webmanifest")
    assert r.mimetype == "application/manifest+json" and r.get_json()["name"] == "Sentinel Vision"
    assert "<title>Sentinel Vision · Start an investigation</title>" in c.get("/").get_data(as_text=True)
    page = c.get("/settings").get_data(as_text=True)
    assert "Simulated by the stub engine" in page and "Last self-test: passed" in page      # one line per model; BU-12
    assert c.get("/cases/CASE-999").status_code == 404 and "Nothing to see here" in c.get("/nope").get_data(as_text=True)


def test_case_creation_and_lookup():
    app, be, c, _ = make_app()
    assert c.post("/api/cases", json={"title": "  "}).status_code == 400            # title required (Q5)
    r = c.post("/api/cases", json={"title": "Viral rally photo", "description": "Sector 12"}).get_json()
    assert r["id"] == "CASE-001" and "created=1" in r["url"]                            # ID on create (Q11)
    c.post("/api/cases", json={"title": "Second"})
    assert be.status("CASE-001") == "New"
    for q in ("1", "001", "case-1", "CASE-001", "RALLY"):
        assert [x["id"] for x in be.search(q)] == ["CASE-001"], q                       # Q18 loose lookup
    page = c.get("/?created=1").get_data(as_text=True)
    assert "Start an investigation" in page and "CASE-002" in page
    assert "Every case on this device" in c.get("/cases").get_data(as_text=True)
    assert "No evidence yet" in c.get("/cases/CASE-001?created=1").get_data(as_text=True)   # W04


def test_intake_registration_queue_outcome_decision_report():
    app, be, c, data = make_app()
    cid = c.post("/api/cases", json={"title": "Case A"}).get_json()["id"]
    good = image_bytes((200, 30, 30), exif_software="Editor 2.0")
    png = image_bytes((10, 200, 10), "PNG", (800, 600))
    gif = image_bytes((5, 5, 5), "GIF", (50, 50))
    s1, s2 = upload(c, cid, "a.jpg", good), upload(c, cid, "b.png", png)
    assert s1["ok"] and s2["ok"] and s1["format"] == "JPEG"
    assert upload(c, cid, "c.gif", gif)["problem"] == "Not supported"                    # P1 format check
    assert upload(c, cid, "d.jpg", b"not an image")["problem"] == "Damaged or not an image"
    assert upload(c, cid, "a-copy.jpg", good)["problem"] == "Same file as a.jpg"
    assert upload(c, cid, "a-again.jpg", good, session="another page")["ok"]           # an abandoned page doesn't count
    assert c.post(f"/api/cases/{cid}/confirm", json={"staging_ids": [s1["staging_id"], upload(c, cid, "e.gif", gif)["staging_id"]]}).status_code == 400
    r = c.post(f"/api/cases/{cid}/confirm", json={"staging_ids": [s1["staging_id"], s2["staging_id"]]}).get_json()
    E1, E2 = f"{cid}.EV-001", f"{cid}.EV-002"                                             # numbered per case (BE-11)
    assert r["evidence_ids"] == [E1, E2] and r["queued"] is False                          # IDs on confirm (Q13)
    ev = be.evidence(E1)
    stored = Path(ev["original_path"])
    assert stored.read_bytes() == good and not os.access(stored, os.W_OK)                  # original kept unchanged
    assert ev["sha256"] == __import__("hashlib").sha256(good).hexdigest()
    assert not Path(ev["working_path"]).exists()                                          # made when screened, not at confirm
    assert c.get(f"/evidence/{E1}/image").status_code == 200                               # the original until then
    assert "Software tag: Editor 2.0" in json.loads(ev["flags_json"])                      # EXIF warning, not proof
    assert be.status(cid) == "Pending Analysis"
    assert "Images being analysed" in c.get(f"/cases/{cid}/analysis").get_data(as_text=True)   # W06

    # A second case confirmed while the first waits joins the one queue behind it (P4-C4); its numbering starts at 1.
    cid2 = c.post("/api/cases", json={"title": "Case B"}).get_json()["id"]
    s3 = upload(c, cid2, "x.jpg", image_bytes((1, 2, 3)))
    assert c.post(f"/api/cases/{cid2}/confirm", json={"staging_ids": [s3["staging_id"]]}).get_json()["evidence_ids"] == [f"{cid2}.EV-001"]
    page = c.get(f"/cases/{cid}/analysis?partial=1").get_data(as_text=True)
    assert "about" not in page.split("min left")[0][-12:]                                   # no estimate before the first finishes (Q23)
    assert be.run_next()                                                                    # E1 screened first
    assert max(Image.open(be.evidence(E1)["working_path"]).size) <= 1400                   # working copy now exists
    assert be.evidence(E1)["queue_status"] == "screened"
    assert c.post(f"/api/cases/{cid}/run/pause").status_code == 200                       # E2 now waits
    assert be.evidence(E2)["queue_status"] == "paused"
    assert be.run_next() and be.evidence(f"{cid2}.EV-001")["queue_status"] == "screened"    # next case went ahead
    assert "Paused: not started yet" in c.get(f"/cases/{cid}/analysis?partial=1").get_data(as_text=True)
    c.post(f"/api/cases/{cid}/run/resume")
    drain(be)
    assert be.status(cid) == "Pending Review"
    page = c.get(f"/cases/{cid}/review").get_data(as_text=True)
    assert "AI model predictions" in page and f"/evidence/{cid}.EV-00" in page              # W08 with the real image
    assert f"{cid} / EV-001  ·" in page and "Decision on this image" in page                 # shown with its Case ID
    o = be.outcome_of(E1)
    assert o["outcome"] in ("No Strong Signal", "Inconclusive", "Flag for Review") and o["reason"]

    # P6: Additional evidence requested, the request (which flags the case), and new evidence linked to it.
    r = c.post(f"/api/evidence/{E1}/decision", json={"value": "Additional evidence requested", "note": "Need the original"}).get_json()
    assert "/notes" in r["url"] and be.status(cid) == "Pending Review"                        # saving never closes (BU-01)
    page = c.get(r["url"]).get_data(as_text=True)
    assert "Need the original" in page and f"Decision on {cid} / EV-001: Additional evidence requested" in page   # W09
    c.post(f"/api/evidence/{E1}/request", json={"needs": ["Original file from the source"]})
    assert be.case(cid)["awaiting"] == 1                                                      # a flag, not a status (BU-05)
    page = c.get(f"/cases/{cid}").get_data(as_text=True)                                     # W02 lists the open request (BU-10)
    assert "EV-001: original file from the source" in page and "Add evidence for EV-001" in page
    assert f"requested_for={cid}.EV-001" in page
    page = c.get("/cases?status=awaiting").get_data(as_text=True)
    assert "Awaiting Additional Evidence (1)" in page and cid in page and cid2 not in page.split("<tbody")[1]
    assert f"Adding evidence requested for {cid} / EV-001" in c.get(f"/cases/{cid}/upload?requested_for={E1}").get_data(as_text=True)
    s4 = upload(c, cid, "a-original.jpg", image_bytes((201, 31, 31)))
    c.post(f"/api/cases/{cid}/confirm", json={"staging_ids": [s4["staging_id"]], "requested_for": E1})
    E3 = f"{cid}.EV-003"
    assert be.evidence(E3)["requested_for"] == E1 and be.case(cid)["awaiting"] == 0        # confirming clears the flag
    drain(be)
    page = c.get(f"/cases/{cid}/review?e={E3}").get_data(as_text=True)
    assert "Compared with EV-001" in page and "added for the EV-001 request" in page      # W08 compared state
    page = c.get(f"/cases/{cid}/upload?requested_for={E1}").get_data(as_text=True)
    assert "EV-001  ·  earlier" in page and f"/evidence/{E1}/image" in page               # W05 side by side
    rep = json.loads(c.get(f"/api/evidence/{E3}/report").get_data(as_text=True))        # W08 Download JSON (P7-F)
    assert rep["evidence_id"] == f"{cid} / EV-003" and rep["requested_for"] == E1 and rep["outcome"]["outcome"]
    r = c.post(f"/api/evidence/{E3}/decision", json={"value": "Refer for examination"}).get_json()
    assert r["remaining"] == 2 and be.status(cid) == "Pending Review"                        # E2, and E1 waiting for evidence
    assert r["url"].endswith(f"e={E2}")                                                      # next: the image with no decision
    assert f'data-eid="{E2}"' in c.get(f"/cases/{cid}/review").get_data(as_text=True)         # W08 opens on it (phase 4)

    # Finalise case (BU-01): No Further Action needs every image decided; Refer for examination can be chosen now.
    page = c.get(f"/cases/{cid}/review?e={E3}&finalise=1").get_data(as_text=True)
    assert f"Finalise case {cid}" in page and "Not available yet: 2 images still need a decision" in page
    assert "Go to EV-002 &gt;" in page and "waiting for additional evidence" in page         # W08 lists them (phase 5)
    r = c.post(f"/api/cases/{cid}/close", json={"final_decision": "No Further Action"})
    assert r.status_code == 400 and "2 images still need a decision (EV-001; EV-002)" in r.get_json()["error"]
    assert "Status: Additional evidence requested" in c.get(f"/cases/{cid}/notes").get_data(as_text=True)   # W09 bar
    r = c.post(f"/api/cases/{cid}/close", json={"final_decision": "Refer for examination", "note": "Send to the lab"})
    assert r.status_code == 200 and be.status(cid) == "Closed"
    assert be.case(cid)["final_decision"] == "Refer for examination"
    for e in (E1, E2, E3):                                          # BE-12: working copies go, originals stay
        assert not Path(be.evidence(e)["working_path"]).exists() and Path(be.evidence(e)["original_path"]).exists()
    r = c.get(f"/evidence/{E1}/image")
    assert r.status_code == 200 and r.mimetype == "image/jpeg"                               # screens show the original
    assert be.latest_decision(E1)["value"] == "Additional evidence requested"             # image decisions kept apart
    assert c.post(f"/api/evidence/{E2}/decision", json={"value": "No Further Action"}).status_code == 400   # read-only once closed

    # P7: the report holds every image, hash, observation, outcome, decision and the history.
    rep = json.loads(c.get(f"/api/cases/{cid}/report").get_data(as_text=True))
    assert [e["evidence_id"] for e in rep["evidence"]] == [f"{cid} / EV-001", f"{cid} / EV-002", f"{cid} / EV-003"]
    assert rep["evidence"][2]["decision"]["value"] == "Refer for examination"
    assert rep["evidence"][1]["decision_text"] == "Not reviewed before referral"            # BU-13
    assert rep["evidence"][0]["decision_text"] == "Additional evidence requested"           # waiting for evidence
    assert rep["evidence"][0]["evidence_request"]["items_json"] == '["Original file from the source"]'
    assert any(h["action"] == "case_closed" for h in rep["history"])
    assert "Not reviewed before referral" in c.get(f"/cases/{cid}/report").get_data(as_text=True)
    c.get(f"/cases/{cid}/report/print")
    assert any(h["detail"] == "Report exported (PDF)" for h in be.conn.execute("SELECT detail FROM history WHERE case_id = ?", (cid,)))

    # Reopen: a child case links to the parent's images and can decide on them; the parent stays Closed (BE-09).
    assert c.post(f"/api/cases/{cid}/reopen", json={"mode": "child", "statement": True, "confirm": cid.lower()}).status_code == 400
    r = c.post(f"/api/cases/{cid}/reopen", json={"mode": "child", "statement": True, "confirm": cid}).get_json()
    child = [x["id"] for x in be.search(cid) if x["id"] != cid][0]
    assert be.case(child)["parent_id"] == cid and be.status(cid) == "Closed" and be.status(child) == "New"   # P0-F
    assert any(f'Typed "{cid}"' in h["detail"] for h in be.conn.execute("SELECT detail FROM history WHERE case_id = ?", (child,)))
    page = c.get(f"/cases/{child}").get_data(as_text=True)
    assert "Demo Investigator" in page and "inherited from " + cid in page                  # history shows who; inherited rows
    page = c.get(f"/cases/{cid}").get_data(as_text=True)
    assert "Refer for examination</strong>" in page and "·  Demo Investigator" in page         # who recorded it (BU-03)
    assert {r[0] for r in be.conn.execute("SELECT actor FROM history UNION SELECT actor FROM decisions "
                                           "UNION SELECT actor FROM evidence_requests")} == {"Demo Investigator"}
    assert "Demo Investigator (placeholder)" in c.get("/settings").get_data(as_text=True)
    assert len(be.lineage_evidence(child)) == 3
    page = c.get(f"/cases/{child}/review?e={E3}").get_data(as_text=True)
    assert f"Decision on this image in {child}" in page and f"In {cid}: Refer for examination" in page
    assert c.post(f"/api/evidence/{E2}/decision", json={"value": "No Further Action", "case": child}).status_code == 200
    assert be.latest_decision(E2, child)["value"] == "No Further Action"                    # kept under the child
    assert be.latest_decision(E2, cid) is None                                               # the parent's stays as it was
    s5 = upload(c, child, "child.jpg", image_bytes((3, 99, 3)))
    c.post(f"/api/cases/{child}/confirm", json={"staging_ids": [s5["staging_id"]], "requested_for": E1})
    assert be.evidence(f"{child}.EV-001")["requested_for"] is None                         # never across cases (P2-C)


def test_failed_confirm_keeps_nothing():
    app, be, c, data = make_app()
    cid = be.create_case("Save fails")
    s1 = be.stage_file(cid, "s1.jpg", image_bytes((60, 1, 1)))
    s2 = be.stage_file(cid, "s2.jpg", image_bytes((61, 1, 1)))
    Path(be.conn.execute("SELECT path FROM staging WHERE id = ?", (s2["staging_id"],)).fetchone()[0]).unlink()
    r = c.post(f"/api/cases/{cid}/confirm", json={"staging_ids": [s1["staging_id"], s2["staging_id"]]})
    assert r.status_code == 400 and r.get_json()["error"].startswith("Nothing was saved: the images could not be stored")
    assert not be.conn.execute("SELECT 1 FROM evidence").fetchone()                         # no records (BU-06)
    assert not [f for f in (Path(data) / "evidence").rglob("*") if f.is_file()]             # no original files
    assert be.conn.execute("SELECT count(*) FROM staging").fetchone()[0] == 2               # still in the upload area
    assert Path(be.conn.execute("SELECT path FROM staging WHERE id = ?", (s1["staging_id"],)).fetchone()[0]).exists()
    be.discard_staged(s2["staging_id"])
    ids, _ = be.confirm(cid, [s1["staging_id"]])                                           # Confirm again works
    assert ids == [f"{cid}.EV-001"]
    orphan = Path(data) / "evidence" / cid / "EV-009.jpg"                                    # left by an older build
    orphan.write_bytes(b"x")
    os.chmod(orphan, 0o444)
    again = Backend(data, StubEngine(0))
    assert not orphan.exists() and Path(again.evidence(ids[0])["original_path"]).exists()  # removed at app start
    assert "save-error" in c.get(f"/cases/{cid}/upload").get_data(as_text=True)            # W05 has the message area


def test_queue_waits_for_the_models():
    class Flaky(StubEngine):
        name, up, stop_mid_image = "flaky", False, False

        def available(self):
            return self.up

        def screen(self, original, working_path, progress):
            if self.stop_mid_image:
                self.stop_mid_image, self.up = False, False
                raise ScreeningUnavailable("models stopped")
            return super().screen(original, working_path, progress)

    eng = Flaky(seconds_per_stage=0)
    app = create_app(tempfile.mkdtemp(), engine=eng, start_worker=False)
    be, c = app.extensions["sentinel"], app.test_client()
    cid = be.create_case("Models down")
    s1, s2 = be.stage_file(cid, "m1.jpg", image_bytes((70, 1, 1))), be.stage_file(cid, "m2.jpg", image_bytes((71, 1, 1)))
    e1, e2 = be.confirm(cid, [s1["staging_id"], s2["staging_id"]])[0]
    assert not be.run_next() and be.evidence(e1)["queue_status"] == "queued"                 # nothing starts (BU-12)
    page = c.get(f"/cases/{cid}/analysis?partial=1").get_data(as_text=True)
    assert "Waiting for the screening models" in page and "Cancel analysis" in page and "checks every 30 s" in page
    assert c.get("/api/status").get_json()["text"].startswith("Status: Waiting  ·  Models: not available (the screening models failed the self-test)")
    assert "Last self-test: failed (the screening models)" in c.get("/settings").get_data(as_text=True)
    eng.up, eng.stop_mid_image = True, True
    be._ready_at = (None, 0.0)
    assert not be.run_next()                                                                 # stopped mid-image
    e = be.evidence(e1)
    assert e["queue_status"] == "queued" and e["attempts"] == 0 and not e["failure"]         # back first in line, not Failed
    assert e["queue_rank"] < be.evidence(e2)["queue_rank"]
    assert any("back in the queue, first in line" in h["detail"] for h in be.conn.execute("SELECT detail FROM history"))
    eng.up = True
    drain(be)                                                                                 # the models are back
    assert be.status(cid) == "Pending Review" and be.evidence(e1)["queue_status"] == "screened"


def test_delete_closed_case():
    app, be, c, data = make_app()
    cid = be.create_case("To delete")
    s1 = be.stage_file(cid, "d1.jpg", image_bytes((80, 1, 1)))
    eid = be.confirm(cid, [s1["staging_id"]])[0][0]
    drain(be)
    original, working = Path(be.evidence(eid)["original_path"]), Path(be.evidence(eid)["working_path"])
    sha = be.evidence(eid)["sha256"]
    r = c.post(f"/api/cases/{cid}/delete", json={"statement": True, "confirm": cid})
    assert r.status_code == 400 and "Only a Closed case" in r.get_json()["error"]              # BU-15: Closed only
    be.decide(eid, "No Further Action")
    be.close(cid, "No Further Action")
    be.reopen(cid, "child", True, cid)
    child = be.children(cid)[0]
    page = c.get(f"/cases/{cid}?delete=1").get_data(as_text=True)
    assert f"Delete closed case {cid}?" in page and "Not available while the case has a child case" in page
    assert c.post(f"/api/cases/{cid}/delete", json={"statement": True, "confirm": cid}).status_code == 400
    be.close(child, "Refer for examination")
    assert c.post(f"/api/cases/{child}/delete", json={"statement": True, "confirm": child.lower()}).status_code == 400
    assert c.post(f"/api/cases/{child}/delete", json={"statement": True, "confirm": child}).status_code == 200
    assert original.exists()                                                                 # the parent's images stay
    r = c.post(f"/api/cases/{cid}/delete", json={"statement": True, "confirm": cid})
    assert r.status_code == 200 and r.get_json()["deleted"] == 1
    assert not original.exists() and not working.exists() and not (Path(data) / "evidence" / cid).exists()
    for t in ("evidence", "decisions", "outcomes", "observations", "nodes"):
        assert not be.conn.execute(f"SELECT 1 FROM {t} WHERE {'case_id' if t != 'outcomes' else 'evidence_id'} = ?",
                                   (cid if t != "outcomes" else eid,)).fetchone(), t
    row = be.case(cid)
    assert row["deleted_at"] and row["deleted_by"] == "Demo Investigator"                    # the row stays, marked Deleted
    last = be.conn.execute("SELECT action, detail FROM history WHERE case_id = ? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
    assert last["action"] == "case_deleted" and f"EV-001 SHA-256 {sha}" in last["detail"]    # history keeps the list
    assert cid not in [x["id"] for x in be.search()]                                         # gone from the lists
    assert c.get(f"/cases/{cid}").status_code == 302
    be.create_case("Another case")                                                           # W01 shows search once a case exists
    assert f"{cid} was deleted" in c.get(f"/?q={cid}").get_data(as_text=True)                # search says when and by whom


def test_integrity_recheck_and_attempts():
    class Tamper(StubEngine):
        name = "tamper"

        def __init__(self, times, original=False):
            super().__init__(0)
            self.times, self.original = times, original

        def screen(self, original, working_path, progress):
            obs = super().screen(original, working_path, progress)
            if self.original:
                self.original = False
                target = Path(working_path).parent.parent / "evidence"
                f = next(p for p in target.rglob("*") if p.is_file())
                os.chmod(f, 0o644)
                f.write_bytes(f.read_bytes() + b"x")
            elif self.times:
                self.times -= 1
                Path(working_path).write_bytes(Path(working_path).read_bytes() + b"x")
            return obs

    for times, original, expect in ((1, False, "screened"), (3, False, "failed"), (0, True, "failed")):
        eng = Tamper(times, original)
        be = Backend(tempfile.mkdtemp(), eng)
        cid = be.create_case("Integrity")
        s = be.stage_file(cid, "i.jpg", image_bytes((90, 9, 9)))
        eid = be.confirm(cid, [s["staging_id"]])[0][0]
        drain(be)
        e = be.evidence(eid)
        assert e["queue_status"] == expect, (times, original, e["queue_status"], e["failure"])
        hist = [h["detail"] for h in be.conn.execute("SELECT detail FROM history WHERE case_id = ?", (cid,))]
        if expect == "screened":
            assert any("Attempt 1" in h and "discarded" in h for h in hist)               # rerun on a fresh clone
        elif original:
            assert e["failure"] == "integrity failure: the original changed during screening" and not be.outcome_of(eid)
        else:
            assert e["failure"].startswith("Cannot be screened") and not be.outcome_of(eid)   # 3 attempts in all


def test_no_case_pass_or_case_result():
    app, be, c, _ = make_app()                       # BE-15 rewound 22 Dec: no case pass, no case result
    cid = be.create_case("Rewound")
    raw = image_bytes((120, 60, 30))
    s1 = be.stage_file(cid, "r1.jpg", raw)
    s2 = be.stage_file(cid, "r2.png", image_bytes((120, 60, 30), "PNG"))
    be.confirm(cid, [s1["staging_id"], s2["staging_id"]])
    drain(be)
    assert not be.conn.execute("SELECT 1 FROM edges WHERE case_id = ? AND kind != 'contains'", (cid,)).fetchone()
    assert "Case result" not in c.get(f"/cases/{cid}").get_data(as_text=True)
    assert "Case result" not in c.get(f"/cases/{cid}/analysis?partial=1").get_data(as_text=True)
    assert not hasattr(be, "case_pass") and not hasattr(be, "case_links")


def test_paused_case_takes_new_images():
    app, be, c, _ = make_app()
    cid = be.create_case("Paused")
    s1, s2 = be.stage_file(cid, "p1.jpg", image_bytes((50, 1, 1))), be.stage_file(cid, "p2.jpg", image_bytes((51, 1, 1)))
    be.confirm(cid, [s1["staging_id"], s2["staging_id"]])
    be.pause(cid)
    s3 = be.stage_file(cid, "p3.jpg", image_bytes((52, 1, 1)))
    ids, _ = be.confirm(cid, [s3["staging_id"]])                    # BE-07: queued and starts in its turn
    assert be.evidence(ids[0])["queue_status"] == "queued"
    assert be.run_next() and be.evidence(ids[0])["queue_status"] == "screened"
    assert {be.evidence(f"{cid}.EV-00{n}")["queue_status"] for n in (1, 2)} == {"paused"}   # only these wait
    assert not be.run_next()
    be.resume(cid)
    drain(be)
    assert be.status(cid) == "Pending Review"


def test_remove_and_start_again():
    app, be, c, _ = make_app()
    cid = c.post("/api/cases", json={"title": "Queue"}).get_json()["id"]
    s = upload(c, cid, "q.jpg", image_bytes((9, 9, 90)))
    c.post(f"/api/cases/{cid}/confirm", json={"staging_ids": [s["staging_id"]]})
    c.post(f"/api/cases/{cid}/run/cancel")
    assert be.status(cid) == "New" and not be.run_next()                                     # back to New, nothing runs
    assert "Start analysis" in c.get(f"/cases/{cid}").get_data(as_text=True)
    c.post(f"/api/cases/{cid}/run/start")
    drain(be)
    assert be.status(cid) == "Pending Review"


def test_queue_survives_restart():
    app, be, c, data = make_app()
    cid = c.post("/api/cases", json={"title": "Restart"}).get_json()["id"]
    s = upload(c, cid, "r.jpg", image_bytes((40, 40, 40)))
    c.post(f"/api/cases/{cid}/confirm", json={"staging_ids": [s["staging_id"]]})
    s2 = upload(c, cid, "r2.jpg", image_bytes((41, 41, 41)))
    c.post(f"/api/cases/{cid}/confirm", json={"staging_ids": [s2["staging_id"]]})
    # crash mid-screening of EV-002 (its one attempt so far), with a half-written working copy left behind
    E1, E2 = f"{cid}.EV-001", f"{cid}.EV-002"
    be.conn.execute("UPDATE evidence SET queue_status = 'screening', attempts = 1 WHERE id = ?", (E2,))
    Path(be.evidence(E2)["working_path"]).write_bytes(b"half")
    again = Backend(data, StubEngine(0))
    e = again.evidence(E2)
    assert e["queue_status"] == "queued" and e["attempts"] == 0                              # retry not used up (BE-02)
    assert not Path(e["working_path"]).exists()                                             # nothing half-saved kept
    assert e["queue_rank"] < again.evidence(E1)["queue_rank"]                          # first in line
    assert any("interrupted by a restart" in h["detail"]
               for h in again.conn.execute("SELECT detail FROM history WHERE case_id = ?", (cid,)))
    assert again.run_next() and again.evidence(E2)["queue_status"] == "screened"           # screened first
    assert max(Image.open(again.evidence(E2)["working_path"]).size) <= 1400
    drain(again)
    again.decide(E1, "Refer for examination")
    again.decide(E2, "Refer for examination")
    again.close(cid, "No Further Action")
    Path(again.evidence(E1)["working_path"]).write_bytes(b"left over")      # e.g. a copy left by an older build
    third = Backend(data, StubEngine(0))
    assert not Path(third.evidence(E1)["working_path"]).exists()            # BE-12: removed at app start


def test_failure_does_not_stop_the_queue():
    class Broken(ScreeningEngine):
        name = "broken"

        def screen(self, original, working_path, progress):
            raise RuntimeError("boom")

    app = create_app(tempfile.mkdtemp(), engine=Broken(), start_worker=False)
    be, c = app.extensions["sentinel"], app.test_client()
    cid = be.create_case("Fails")
    s = be.stage_file(cid, "f.jpg", image_bytes((7, 7, 7)))
    eid = be.confirm(cid, [s["staging_id"]])[0][0]
    drain(be)                                                                                 # retries once, then fails
    e = be.evidence(eid)
    assert e["queue_status"] == "failed" and e["attempts"] == 2                               # Q8 (BU-02)
    assert e["failure"] == "the models could not read this image (tried twice)" and e["failed_stage"]
    assert be.outcome_of(eid) is None and be.status(cid) == "Pending Review"                  # a cause, no outcome
    page = c.get(f"/cases/{cid}/analysis?partial=1").get_data(as_text=True)
    assert "Failed: the models could not read this image" in page and f'data-retry="{eid}"' in page   # W07
    page = c.get(f"/cases/{cid}/review").get_data(as_text=True)
    assert "Screening failed: the models could not read this image" in page and "You can still record a decision" in page
    assert c.post(f"/api/evidence/{eid}/decision", json={"value": "Refer for examination"}).status_code == 200
    assert c.post(f"/api/evidence/{eid}/retry").status_code == 200                           # back to the end of the queue
    assert be.evidence(eid)["queue_status"] == "queued" and be.status(cid) == "Pending Analysis"
    assert c.post(f"/api/evidence/{eid}/retry").status_code == 400                           # only a failed image
    drain(be)
    rep = be.report(cid)
    assert rep["evidence"][0]["failure"] and rep["evidence"][0]["outcome"] is None              # cause, no outcome (Q9)


def test_worker_thread_screens_in_background():
    import time
    data = tempfile.mkdtemp()
    app = create_app(data, engine=StubEngine(seconds_per_stage=0.02), start_worker=True)
    be, c = app.extensions["sentinel"], app.test_client()
    cid = c.post("/api/cases", json={"title": "Threaded"}).get_json()["id"]
    ids = [upload(c, cid, f"t{i}.jpg", image_bytes((i * 40, 5, 5)))["staging_id"] for i in range(3)]
    c.post(f"/api/cases/{cid}/confirm", json={"staging_ids": ids})
    status_seen = c.get("/api/status").get_json()["text"]
    deadline = time.time() + 10
    while be.status(cid) != "Pending Review" and time.time() < deadline:
        time.sleep(0.1)
    be.stop_worker()
    assert be.status(cid) == "Pending Review", be.status(cid)
    assert status_seen.startswith("Status: Analysing CASE-001") or status_seen.startswith("Status: Ready")
    assert c.get("/api/status").get_json()["text"].startswith("Status: Ready")


def test_database_rules():
    app, be, c, _ = make_app()
    a = be.create_case("A")
    b = be.create_case("B")
    conn = be.conn
    for sql in ("UPDATE history SET detail = 'x'", "DELETE FROM history"):
        try:
            conn.execute(sql)
            raise AssertionError("history must be append-only")
        except sqlite3.IntegrityError:
            pass
    sa, sb = be.stage_file(a, "a.jpg", image_bytes((1, 1, 1))), be.stage_file(b, "b.jpg", image_bytes((2, 2, 2)))
    be.confirm(a, [sa["staging_id"]])
    be.confirm(b, [sb["staging_id"]])
    na = conn.execute("SELECT id FROM nodes WHERE case_id = ?", (a,)).fetchone()[0]
    nb = conn.execute("SELECT id FROM nodes WHERE case_id = ?", (b,)).fetchone()[0]
    try:
        conn.execute("INSERT INTO edges (case_id, source_id, target_id, kind, method, created_at) VALUES (?,?,?, 'same_source', 'dhash', 'x')",
                     (a, na, nb))
        raise AssertionError("an edge must not cross cases")
    except sqlite3.IntegrityError:
        pass
    try:
        conn.execute("UPDATE evidence SET case_id = ? WHERE id = ?", (b, f"{a}.EV-001"))
        raise AssertionError("evidence must stay with its case")
    except sqlite3.IntegrityError:
        pass


def test_outcome_engine():
    def obs(scores, votes=None, signal=0.0, blocking=False):
        return {"models": [{"score": s, "weight": w, "vote": (votes or ["Signal" if s >= 0.5 else "Low signal"] * 3)[i]}
                           for i, (s, w) in enumerate(zip(scores, (0.45, 0.35, 0.20)))],
                "diagnostics": {"signal": signal}, "limitations": [{"text": "no face", "blocking": True}] if blocking else []}
    assert outcome.decide(obs([0.1, 0.1, 0.1]))[0] == "No Strong Signal"
    assert outcome.decide(obs([0.1, 0.1, 0.1]))[3] == "strong"
    assert outcome.decide(obs([0.9, 0.9, 0.9]))[0] == "Flag for Review"
    assert outcome.decide(obs([0.5, 0.5, 0.5]))[0] == "Inconclusive"
    assert outcome.decide(obs([0.9, 0.9, 0.1]))[1].startswith("The classifiers disagree")
    assert outcome.decide(obs([0.1, 0.1, 0.1], blocking=True))[0] == "Inconclusive"
    assert outcome.decide(obs([None, 0.1, 0.1], votes=["x"] * 3))[1] == "A required model could not score this image."


class CancelAt(StubEngine):
    """Cancels its own case when screening reaches one stage, as if the button were pressed then."""
    def __init__(self, stage):
        super().__init__(0)
        self.at, self.be, self.cid = stage, None, None

    def screen(self, original, working_path, progress):
        def step(stage):
            progress(stage)
            if stage == self.at and self.cid:
                self.be.cancel_analysis(self.cid)
        return super().screen(original, working_path, step)


def staged_case(be, n, start=10):
    cid = be.create_case("Cancel")
    ids = [be.stage_file(cid, f"c{i}.jpg", image_bytes((start + i, 9, 9)))["staging_id"] for i in range(n)]
    return cid, be.confirm(cid, ids)[0]


def test_cancel_analysis():
    """BU-16: waiting images at once, the running one at its next stage, nothing saved, saved results stay."""
    for stage in ("Metadata", "AI models", "Decision"):                 # Decision: no later stage left to stop at
        eng = CancelAt(stage)
        app = create_app(tempfile.mkdtemp(), engine=eng, start_worker=False)
        be, c = app.extensions["sentinel"], app.test_client()
        cid, (e1, e2, e3) = staged_case(be, 3)
        other, (x1,) = staged_case(be, 1, 90)
        assert be.run_next()                                            # EV-001 has a saved result
        page = c.get(f"/cases/{cid}/analysis?partial=1").get_data(as_text=True)
        assert "Cancel analysis" in page and "EV-002 and EV-003 become Not analysed; saved results stay." in page
        eng.be, eng.cid = be, cid
        assert be.run_next()
        eng.cid = None
        assert [be.evidence(e)["queue_status"] for e in (e1, e2, e3)] == ["screened", "removed", "removed"], stage
        row = be.evidence(e2)
        assert row["attempts"] == 0 and not row["cancel_requested"] and not row["failure"] and not row["stage"]
        assert not be.outcome_of(e2) and not be.observation(e2) and not Path(row["working_path"]).exists()
        assert be.outcome_of(e1)
        assert be.run_next() and be.evidence(x1)["queue_status"] == "screened"            # the next case starts
        page = c.get(f"/cases/{cid}/analysis?partial=1").get_data(as_text=True)
        assert "Not analysed" in page and "Start analysis" in page and "data-cancel=" not in page
        assert "Start analysis" in c.get(f"/cases/{cid}").get_data(as_text=True)
        assert c.post(f"/api/cases/{cid}/run/cancel").status_code == 400                  # nothing left to cancel
        c.post(f"/api/cases/{cid}/run/start")
        drain(be)
        assert be.status(cid) == "Pending Review" and be.outcome_of(e2) and be.outcome_of(e3)
        said = " ".join(h["detail"] for h in be.conn.execute("SELECT detail FROM history WHERE case_id = ?", (cid,)))
        assert "Analysis cancelled: 1 waiting image not analysed; EV-002 stops at its next stage" in said


def test_cancel_paused_error_and_restart():
    app, be, c, data = make_app()
    cid, (e1, e2) = staged_case(be, 2)
    be.pause(cid)
    assert c.post(f"/api/cases/{cid}/run/cancel").status_code == 200                      # paused images too
    assert be.status(cid) == "New" and be.evidence(e2)["queue_status"] == "removed"
    be.start_analysis(cid)
    # the app stops before the image does: it comes back Not analysed, not queued
    be.conn.execute("UPDATE evidence SET queue_status = 'screening', attempts = 1, cancel_requested = 1 WHERE id = ?", (e1,))
    again = Backend(data, StubEngine(0))
    assert again.evidence(e1)["queue_status"] == "removed" and again.evidence(e1)["cancel_requested"] == 0
    assert again.evidence(e2)["queue_status"] == "queued"

    class Breaks(CancelAt):                                                 # an error after the cancel isn't a failure
        def screen(self, original, working_path, progress):
            self.be.cancel_analysis(self.cid)
            raise RuntimeError("stopped")
    eng = Breaks("")
    be2 = Backend(tempfile.mkdtemp(), eng)
    cid, (e1,) = staged_case(be2, 1)
    eng.be, eng.cid = be2, cid
    assert be2.run_next() and be2.evidence(e1)["queue_status"] == "removed" and not be2.evidence(e1)["failure"]


def test_old_database_gets_title_case_outcomes():
    """BU-18: saved outcomes are renamed, history keeps its wording, and the rule accepts only the new labels."""
    app, be, c, data = make_app()
    cid, ids = staged_case(be, 2)
    drain(be)
    be.conn.executescript("""PRAGMA foreign_keys = OFF; DROP TABLE outcomes;
        CREATE TABLE outcomes (evidence_id TEXT PRIMARY KEY REFERENCES evidence(id), case_id TEXT NOT NULL REFERENCES cases(id),
          outcome TEXT NOT NULL CHECK (outcome IN ('No strong signal', 'Inconclusive', 'Flag for review')),
          reason TEXT NOT NULL, combined REAL, strength TEXT, created_at TEXT NOT NULL);
        ALTER TABLE evidence DROP COLUMN cancel_requested;""")
    for e, old in zip(ids, ("No strong signal", "Flag for review")):
        be.conn.execute("INSERT INTO outcomes VALUES (?,?,?,'why',0.5,'weak','2026-12-22T00:00:00+00:00')", (e, cid, old))
    be.log(be.conn, cid, "screening_finished", "Screening finished for EV-001: No strong signal")
    kept = Path(data) / "sentinel.sqlite3.before-upgrade"
    assert not kept.exists()
    for _ in range(2):                                                      # safe to run again
        again = Backend(data, StubEngine(0))
        assert [again.outcome_of(e)["outcome"] for e in ids] == ["No Strong Signal", "Flag for Review"]
    copy = sqlite3.connect(kept)                                          # the older database is kept as it was
    assert [r[0] for r in copy.execute("SELECT outcome FROM outcomes ORDER BY evidence_id")] == ["No strong signal", "Flag for review"]
    copy.close()
    assert again.outcome_of(ids[0])["reason"] == "why" and again.evidence(ids[0])["cancel_requested"] == 0
    assert again.conn.execute("SELECT 1 FROM history WHERE detail LIKE '%: No strong signal'").fetchone()
    assert not again.conn.execute("PRAGMA foreign_key_check").fetchall()
    try:
        again.conn.execute("UPDATE outcomes SET outcome = 'Flag for review'")
        raise AssertionError("only the Title Case labels are allowed")
    except sqlite3.IntegrityError:
        pass


def test_sidebar_steps():
    """UB-10: greyed-out steps by case status, with the reason; the step you are on is never greyed out."""
    app, be, c, _ = make_app()

    def off(url):
        html = c.get(url).get_data(as_text=True)
        return [int(part[0]) for part in html.split('data-step="')[1:] if 'aria-disabled="true"' in part.split(">")[0]]
    cid = be.create_case("Steps")
    assert off(f"/cases/{cid}") == [2, 3, 4, 5] and off(f"/cases/{cid}/analysis") == [3, 4, 5]
    assert "No images yet: upload evidence first" in c.get(f"/cases/{cid}").get_data(as_text=True)
    sid = be.stage_file(cid, "a.jpg", image_bytes((5, 5, 5)))["staging_id"]
    eid = be.confirm(cid, [sid])[0][0]
    page = c.get(f"/cases/{cid}").get_data(as_text=True)
    assert off(f"/cases/{cid}") == [3, 4, 5] and "View analysis status" in page and "0 of 1 images done" in page
    drain(be)
    assert off(f"/cases/{cid}") == [4]
    be.decide(eid, "Additional evidence requested")
    assert off(f"/cases/{cid}") == []
    be.decide(eid, "Refer for examination", "Face edge looks odd")
    be.close(cid, "Refer for examination")
    assert off(f"/cases/{cid}") == [1, 4]
    page = c.get(f"/cases/{cid}/report").get_data(as_text=True)
    assert "Reopen case to add evidence" in page and f"/cases/{cid}?reopen=1" in page and "Analyse another image" not in page
    page = c.get(f"/cases/{cid}/review").get_data(as_text=True)
    assert "Face edge looks odd" in page and "Back to case dashboard" in page and "Download PDF" not in page


def test_other_websites_cannot_change_a_case():
    app, be, c, _ = make_app()
    for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Origin": "https://evil.example"}, {"Origin": "null"}):
        assert c.post("/api/cases", json={"title": "X"}, headers=headers).status_code == 403, headers
    assert not be.search("")
    for headers in ({"Sec-Fetch-Site": "same-origin"}, {"Origin": "http://localhost"}, {}):
        assert c.post("/api/cases", json={"title": "X"}, headers=headers).status_code == 200, headers
    assert c.get("/", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200                 # links still open


def test_closed_case_is_read_only():
    app, be, c, _ = make_app()
    cid, (e1,) = staged_case(be, 1)
    be.cancel_analysis(cid)
    be.close(cid, "Refer for examination", "first")
    assert c.post(f"/api/cases/{cid}/close", json={"final_decision": "Refer for examination", "note": "second"}).status_code == 400
    assert be.case(cid)["final_note"] == "first" and len(be.final_reports(cid)) == 1
    assert c.post(f"/api/cases/{cid}/notes", json={"notes": "x"}).status_code == 400
    assert c.post(f"/api/cases/{cid}/run/start").status_code == 400
    be.delete_case(cid, True, cid)
    body = {"mode": "continue", "statement": True, "confirm": cid}
    assert c.post(f"/api/cases/{cid}/reopen", json=body).status_code == 400                 # a deleted case stays deleted


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("PASS", t.__name__)
    print(f"ALL PASS ({len(tests)} tests)")
