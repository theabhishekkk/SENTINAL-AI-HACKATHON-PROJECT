"""Click through every screen and API flow.

Local:  PYTHONPATH=build/deps python3 smoke_test.py
Remote: python3 smoke_test.py https://<function-url>   (resets the sample data first)
"""
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else None

if BASE:
    def call(method, path, body=None):
        req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
    STAGE = 1.2
else:
    os.environ["STATE_FILE"] = os.path.join(tempfile.mkdtemp(), "state.json")
    os.environ["SECONDS_PER_STAGE"] = "0.15"
    import app as appmod
    client = appmod.app.test_client()
    STAGE = 0.15

    def call(method, path, body=None):
        r = client.open(path, method=method, json=body)
        return r.status_code, r.get_data(as_text=True)

ok = True


def check(label, status, text, *needles, code=200):
    global ok
    missing = [n for n in needles if n not in text]
    good = status == code and not missing
    ok &= good
    print(("PASS" if good else "FAIL"), label, status, ("missing: " + ", ".join(missing)) if missing else "")


call("POST", "/api/reset")
check("tab title leads with the name", *call("GET", "/cases"), "<title>Sentinel Vision · All cases</title>",
      'rel="manifest"', "og:image", "brand/logo.svg")
check("branded 404", *call("GET", "/no-such-page"), "Nothing to see here", code=404)
pages = [
    ("/", ["Start an investigation", "Recent cases", "View all cases (3)", "Status: Ready"]),
    ("/?new=1", ["Create a new case", "Case title (required)", "Assigned automatically", "Discard this new case?"]),
    ("/?q=case1", ["Results for “case1”  ·  1 case", "CASE-001", "Clear search"]),
    ("/?q=fraud+ring", ["No case matches “fraud ring”", "Try the Case ID"]),
    ("/cases?status=Pending+Analysis", ["No Pending Analysis cases", "Show all cases"]),
    ("/cases?status=Closed&q=fraud", ["No Closed case matches “fraud”", "Clear search"]),
    ("/cases", ["Every case on this device", "All (3)", "Pending Review (1)", "Closed (1)", "2 of 3"]),
    ("/cases?new=1", ["Create a new case"]),
    ("/cases?status=Closed", ["CASE-002"]),
    ("/cases/CASE-001", ["Evidence in this case (3)", "EV-001", "Additional evidence requested", "Refer for examination",
                         "Case actions", "Record final decision"]),
    ("/cases/CASE-002", ["Reopen case", "Final decision: <strong>No Further Action"]),
    ("/cases/CASE-002?reopen=1", ["Reopen closed case CASE-002?", "Start a child case", "To confirm, type CASE-002 below"]),
    ("/cases/CASE-003", ["No evidence yet", "Add image evidence", "Records (0)"]),
    ("/cases/CASE-003/upload", ["Drag and drop images here", "Browse files", "Discard images?", "Confirm and start analysis"]),
    ("/cases/CASE-001/analysis", ["Overall progress", "Preprocess", "View results"]),
    ("/cases/CASE-001/review", ["Decision on this image", "Finalise case", "Additional evidence requested", "AI model predictions",
                                "Mirror", "Download PDF", "Original SHA-256"]),
    ("/cases/CASE-001/notes", ["Why more evidence is needed", "Evidence requested", "Save as Awaiting Additional Evidence"]),
    ("/cases/CASE-001/report", ["Report preview", "2. Evidence IDs (CASE-001 / EV-001) and hashes", "3. Findings and the decision on each image", "What next?", "Record final decision"]),
    ("/cases/CASE-001/report/print", ["Case report", "6. Final decision"]),
    ("/settings", ["Reset sample data", "Combined 0.45 / 0.35 / 0.20 into one score"]),
    ("/manifest.webmanifest", ['"name": "Sentinel Vision"', "icon-maskable-512.png"]),
    ("/static/brand/logo.svg", ["<svg"]),
    ("/api/cases/CASE-001/report", ["sha256", "models_credited"]),
]
for path, needles in pages:
    check("GET " + path, *call("GET", path), *needles)

s, t = call("POST", "/api/cases", {"title": "Smoke test case", "description": "x"})
cid = json.loads(t)["id"]
check("create case " + cid, s, t, "created=1")
check("W04 empty dashboard", *call("GET", f"/cases/{cid}?created=1"), f"Case {cid} created", "No evidence yet")
files = [{"key": "a", "name": "a.jpg", "type": "image/jpeg", "size": 1000, "sha256": "aa" * 32, "decodable": True},
         {"key": "b", "name": "b.heic", "type": "image/heic", "size": 1000, "sha256": "bb" * 32, "decodable": False},
         {"key": "c", "name": "c.jpg", "type": "image/jpeg", "size": 1000, "sha256": "aa" * 32, "decodable": True}]
s, t = call("POST", f"/api/cases/{cid}/files/check", {"files": files})
res = {r["key"]: r["ok"] for r in json.loads(t)["results"]}
check("file checks (unsupported + duplicate)", s, t, "Not supported", "Same file as")
ok &= res == {"a": True, "b": False, "c": False}
batch = [files[0], {**files[1], "type": "image/png", "sha256": "cc" * 32, "decodable": True}]
s, t = call("POST", f"/api/cases/{cid}/confirm", {"files": batch})
check("confirm batch gets EV IDs", s, t, "EV-005", "EV-006")
check("W06 just started", *call("GET", f"/cases/{cid}/analysis"), "Images being analysed (locked while analysis runs)")
s2, t2 = call("POST", "/api/cases", {"title": "Queued case"})
cid2 = json.loads(t2)["id"]
check("second batch queues", *call("POST", f"/api/cases/{cid2}/confirm", {"files": [{**files[0], "sha256": "dd" * 32}]}), '"queued":true')
check("W07 queued state", *call("GET", f"/cases/{cid2}/analysis"), "Waiting in the queue", "Cancel analysis")
check("cancel (BU-16)", *call("POST", f"/api/cases/{cid2}/run/cancel"), "ok")
check("W02 offers Start analysis", *call("GET", f"/cases/{cid2}"), "Start analysis", "Nothing analysed yet")
check("start again", *call("POST", f"/api/cases/{cid2}/run/start"), "ok")
check("status bar shows waiting", *call("GET", "/api/status"), "1 waiting")
check("leave dialog: pause", *call("POST", f"/api/cases/{cid}/run/pause"), "ok")
time.sleep(STAGE * 7 + 1)
check("W07 paused state", *call("GET", f"/cases/{cid}/analysis"), "Paused after EV-005", "Resume analysis")
check("resume", *call("POST", f"/api/cases/{cid}/run/resume"), "ok")
time.sleep(STAGE * 7 * 2 + 1.5)
check("both batches finish", *call("GET", f"/cases/{cid}/analysis?partial=1"), "View results")
check("queued case finished", *call("GET", f"/cases/{cid2}/analysis?partial=1"), "Complete: results ready")
s, t = call("POST", "/api/evidence/EV-005/decision", {"value": "Additional evidence requested", "note": "need original"})
check("additional evidence requested -> W09", s, t, "/notes")
check("W09 shows request", *call("GET", f"/cases/{cid}/notes"), "need original", "Needs evidence")
check("W05 opened from W09 shows the request", *call("GET", f"/cases/{cid}/upload?requested_for=EV-005"),
      f"Adding evidence requested for {cid} / EV-005", "EV-005  ·  earlier", "both images move together")
check("sidebar has Exit case", *call("GET", f"/cases/{cid}"), "Exit case")
s, t = call("POST", "/api/evidence/EV-005/request", {"needs": ["Original file from the source"], "awaiting": True})
check("save as awaiting", s, t, f"/cases/{cid}")
check("image report (W08 Download JSON)", *call("GET", "/api/evidence/EV-006/report"), '"evidence_id": "EV-006"')
check("No Further Action needs every image decided (BU-01)",
      *call("POST", f"/api/cases/{cid}/close", {"final_decision": "No Further Action"}), "2 images still need a decision", code=400)
s, t = call("POST", "/api/evidence/EV-006/decision", {"value": "Refer for examination"})
check("saving a decision never closes the case (BU-01)", s, t, '"remaining":1')       # EV-005 waits for evidence
check("waiting for evidence still blocks No Further Action",
      *call("POST", f"/api/cases/{cid}/close", {"final_decision": "No Further Action"}), "EV-005", code=400)
check("W08 Finalise case dialog", *call("GET", f"/cases/{cid}/review?e=EV-006&finalise=1"), f"Finalise case {cid}", "Record final decision")
s, t = call("POST", f"/api/cases/{cid}/close", {"final_decision": "Refer for examination"})
check("Finalise case closes the case", s, t, "/report")
check("W10 closed", *call("GET", f"/cases/{cid}/report"), "Closed", "Refer for examination")
check("closed upload goes to reopen", *call("GET", f"/cases/{cid}/upload"),
      *(["Reopen closed case"] if BASE else []), code=200 if BASE else 302)  # urllib follows the redirect
check("reopen needs exact Case ID", *call("POST", f"/api/cases/{cid}/reopen", {"mode": "child", "statement": True, "confirm": cid.lower()}), "", code=400)
s, t = call("POST", f"/api/cases/{cid}/reopen", {"mode": "child", "statement": True, "confirm": cid})
check("reopen as child", s, t, "/upload")
check("parent ID finds child", *call("GET", "/?q=" + cid), "2 cases")
check("W02b says why it can't delete (child case)", *call("GET", f"/cases/{cid}?delete=1"),
      f"Delete closed case {cid}?", "Not available while the case has a child case")
check("delete refused while a child links to it (BU-15)",
      *call("POST", f"/api/cases/{cid}/delete", {"statement": True, "confirm": cid}), "child case", code=400)
if BASE:
    call("POST", "/api/reset")
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
