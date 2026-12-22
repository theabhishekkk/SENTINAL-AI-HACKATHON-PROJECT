"""Sentinel Vision wireframe prototype: the W01 to W10 screens with a dummy backend.

Screens follow the Excalidraw+ "UX Workflow" canvas (frames C0-C to C5-C). Pages are
Flask + Jinja (the team's chosen stack), with plain JavaScript only where a screen
changes live (Upload checks, analysis progress). Every result is sample data. Images
never leave the browser: only the file name, size, type, dimensions and the SHA-256
worked out in the browser are sent to this backend.
"""
import hashlib
import json
import os
import re
import statistics
import time
from datetime import datetime, timedelta, timezone

from flask import Flask, Response, abort, g, jsonify, redirect, render_template, request, send_from_directory, url_for

import store

IST = timezone(timedelta(hours=5, minutes=30))
STAGES = ["Preprocess", "Metadata", "Quality", "Face", "AI models", "Forensics", "Decision"]
SECONDS_PER_STAGE = float(os.environ.get("SECONDS_PER_STAGE", "1.2"))
STATUSES = ["New", "Pending Analysis", "Pending Review", "Closed"]
OUTCOMES = ["No Further Action", "Refer for examination"]  # case and image outcomes when finalising
NEEDS_MORE = "Additional evidence requested"
EVIDENCE_NEEDS = ["Original file from the source", "Higher-resolution copy", "Uncompressed export"]
MODELS = [
    ("ViT deepfake vs real", "dima806/deepfake_vs_real_image_detection", 0.45),
    ("Deep-Fake-Detector-v2", "prithivMLmods/Deep-Fake-Detector-v2-Model", 0.35),
    ("SigLIP2 AI vs deepfake vs real", "prithivMLmods/AI-vs-Deepfake-vs-Real-Siglip2", 0.20),
]
VIEW_WEIGHTS = {"full": 0.50, "face": 0.30, "mirror": 0.20}
ALLOWED_TYPES = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WebP"}
MAX_BYTES = 20 * 1024 * 1024

app = Flask(__name__)


def spi():
    return SECONDS_PER_STAGE * len(STAGES)


# ---------------------------------------------------------------- state

@app.before_request
def load_state():
    g.state = store.load()
    g.dirty = tick(g.state, time.time())


@app.after_request
def save_state(resp):
    if getattr(g, "dirty", False):
        store.save(g.state)
    return resp


def touch(case, text, now=None):
    now = now or time.time()
    case["updated_at"] = now
    case["history"].append({"at": now, "text": text})
    g.dirty = True


def get_case(cid):
    case = g.state["cases"].get(cid.upper())
    if not case:
        abort(404)
    if case.get("deleted_at") and request.method == "GET" and not request.path.startswith("/api/"):
        abort(redirect(url_for("w01", q=case["id"])))
    return case


# ---------------------------------------------------------------- dummy screening

def fake_screen(sha256):
    """Deterministic sample results from the file hash: the same file always gets the same result."""
    b = hashlib.sha256(("sentinel-demo:" + sha256).encode()).digest()
    base = b[0] / 255
    face_found = b[6] >= 60
    clamp = lambda v: min(0.98, max(0.02, v))
    models = []
    for i, (name, repo, weight) in enumerate(MODELS):
        m = clamp(base + (b[1 + i] / 255 - 0.5) * 0.45)
        views = {"full": clamp(m + (b[9 + i] / 255 - 0.5) * 0.12),
                 "face": clamp(m + (b[12 + i] / 255 - 0.5) * 0.2) if face_found else None,
                 "mirror": clamp(m + (b[15 + i] / 255 - 0.5) * 0.12)}
        used = {k: w for k, w in VIEW_WEIGHTS.items() if views[k] is not None}
        weighted = sum(views[k] * w for k, w in used.items()) / sum(used.values())
        models.append({"name": name, "repo": repo, "weight": weight, "views": views, "weighted": weighted,
                       "vote": "Manipulated" if weighted >= 0.5 else "Authentic"})
    ela, noise = b[4] / 255, b[5] / 255
    ensemble = sum(m["weighted"] * m["weight"] for m in models)
    fused = 0.92 * ensemble + 0.08 * (ela + noise) / 2
    spread = statistics.pstdev([m["weighted"] for m in models])
    agree = len({m["vote"] for m in models}) == 1
    if spread > 0.30:
        outcome, why = "Inconclusive", "The three models disagree too much to give a signal."
    elif fused >= 0.75:
        outcome, why = "Flag for Review", "Most signals point to possible manipulation."
    elif fused < 0.40:
        outcome, why = "No Strong Signal", "No model or check found a strong sign of manipulation."
    else:
        outcome, why = "Inconclusive", "The signals sit between the two cutoffs."
    exif = ["No EXIF data (common after messaging apps)", "Software tag: edited with an image editor",
            "No metadata warnings"][b[8] % 3]
    return {"outcome": outcome, "why": why, "combined": round(fused * 100), "spread": round(spread, 2),
            "agree": agree, "models": models, "ela": round(ela, 2), "noise": round(noise, 2),
            "face_found": face_found, "scan_time": 5 + b[7] % 9, "exif": exif}


def result_of(ev):
    return fake_screen(ev["sha256"]) if ev.get("analysed_at") else None


# ---------------------------------------------------------------- analysis queue (Q29 rules)

def tick(st, now):
    """Advance the simulated analysis: one run at a time on the device, first come first served."""
    changed = False
    runs = st["runs"]
    for _ in range(50):
        progressed = False
        for r in [r for r in runs.values() if r["state"] == "running"]:
            n = len(r["evidence_ids"])
            done = r["base"] + int((now - r["start_at"]) // spi())
            target = n if r.get("pause_at") is None else min(n, r["pause_at"])
            for i, eid in enumerate(r["evidence_ids"][r["base"]:min(done, target)], start=r["base"]):
                ev = st["evidence"][eid]
                if not ev["analysed_at"]:
                    ev["analysed_at"] = r["start_at"] + (i + 1 - r["base"]) * spi()
                    changed = True
            if done >= target:
                end = r["start_at"] + (target - r["base"]) * spi()
                case = st["cases"][r["case_id"]]
                r["base"], r["pause_at"] = target, None
                if target >= n:
                    r["state"], r["finished_at"] = "done", end
                    case["history"].append({"at": end, "text": f"Screening finished for {n} image{'s' * (n != 1)}"})
                else:
                    r["state"], r["paused_at"] = "paused", end
                    r["paused_after"] = r["evidence_ids"][target - 1]
                    case["history"].append({"at": end, "text": f"Analysis paused after {r['paused_after']}"})
                case["updated_at"] = end
                st["device_free_at"] = end
                progressed = changed = True
        if not any(r["state"] == "running" for r in runs.values()):
            queued = sorted((r for r in runs.values() if r["state"] == "queued"), key=lambda r: r["queue_key"])
            if queued:
                r = queued[0]
                r["state"] = "running"
                r["start_at"] = max(st.get("device_free_at", 0), r["queued_at"])
                st["cases"][r["case_id"]]["history"].append({"at": r["start_at"], "text": "Analysis started"})
                progressed = changed = True
        if not progressed:
            break
    return changed


def running_run(st):
    return next((r for r in st["runs"].values() if r["state"] == "running"), None)


def case_runs(st, cid):
    return sorted((r for r in st["runs"].values() if r["case_id"] == cid and r["state"] != "removed"),
                  key=lambda r: r["queued_at"], reverse=True)


def cancelled_run(st, cid):
    """The newest cancelled run with images that were not analysed; Start analysis queues it again."""
    return next((r for r in reversed(list(st["runs"].values())) if r["case_id"] == cid and r["state"] == "removed"
                 and any(not st["evidence"][e]["analysed_at"] for e in r["evidence_ids"])), None)


def active_case_run(st, cid):
    return next((r for r in case_runs(st, cid) if r["state"] in ("queued", "running", "paused")), None)


def image_row(st, r, i, eid, now):
    ev = st["evidence"][eid]
    res = fake_screen(ev["sha256"])
    face_skip = not res["face_found"]
    row = {"id": eid, "name": ev["name"], "stages": [], "lines": [], "ready": False}
    if ev["analysed_at"]:
        stage = len(STAGES)
        row["ready"] = True
        row["lines"].append("Complete: results ready")
    elif r["state"] == "running" and i == r["base"] + int((now - r["start_at"]) // spi()):
        image_start = r["start_at"] + (i - r["base"]) * spi()
        frac = max(0.0, (now - image_start) / SECONDS_PER_STAGE)
        stage = min(len(STAGES) - 1, int(frac))
        name = STAGES[stage]
        if name == "AI models":
            row["lines"].append(f"Running: AI model inference ({int((frac - stage) * 3)} of 3 models done)")
        elif stage == 0:
            row["lines"].append("Preprocessing running")
        else:
            row["lines"].append(f"{STAGES[stage - 1]} done  ·  {name} running")
    else:
        stage = -1
        row["lines"].append({"running": "Queued", "queued": "Waiting in the queue",
                             "paused": "Paused: not started yet"}.get(r["state"], "Waiting"))
    for k, name in enumerate(STAGES):
        if name == "Face" and face_skip and stage > k:
            state = "skipped"
        elif stage > k:
            state = "done"
        elif stage == k:
            state = "running"
        else:
            state = "waiting"
        row["stages"].append({"name": name, "state": state})
    if face_skip and stage > 3:
        row["lines"].append("Limitation: no face found, so face-based checks will be skipped")
    return row


def run_view(st, r, now=None):
    if not r:
        return None
    now = now or time.time()
    n = len(r["evidence_ids"])
    done = sum(1 for eid in r["evidence_ids"] if st["evidence"][eid]["analysed_at"])
    rows = [image_row(st, r, i, eid, now) for i, eid in enumerate(r["evidence_ids"])]
    running = running_run(st)
    ahead = None
    if r["state"] == "queued" and running:
        ahead = {"case_id": running["case_id"], "done": sum(1 for e in running["evidence_ids"] if st["evidence"][e]["analysed_at"]),
                 "total": len(running["evidence_ids"])}
    left = 0
    if r["state"] in ("running", "queued"):
        left = max(1, round((n - done) * spi() / 60)) if n > done else 0
    return {"id": r["id"], "case_id": r["case_id"], "state": r["state"], "total": n, "done": done,
            "percent": int(100 * done / n) if n else 100, "rows": rows, "ahead": ahead,
            "evidence_ids": r["evidence_ids"], "queued_at": r["queued_at"], "start_at": r.get("start_at"),
            "paused_at": r.get("paused_at"), "paused_after": r.get("paused_after"), "minutes_left": left,
            "just_started": r["state"] == "running" and done == 0,
            "cancel_text": (f"{done} of {n} images done. The images not finished become Not analysed and nothing from them is "
                            "saved; saved results stay.") if r["state"] in ("queued", "running", "paused") else None,
            "label": {"queued": "Queued", "running": "Analysing", "paused": "Paused", "done": "Finished"}[r["state"]]}


# ---------------------------------------------------------------- derived case fields (Q1)

def all_evidence_ids(st, c):
    ids = list(c["evidence_ids"])
    if c.get("parent"):
        ids = all_evidence_ids(st, st["cases"][c["parent"]]) + ids
    return ids


def case_status(st, c):
    if c["closed"]:
        return "Closed"
    if active_case_run(st, c["id"]):
        return "Pending Analysis"
    if any(st["evidence"][e]["analysed_at"] for e in c["evidence_ids"]):   # own evidence only (P0-C2)
        return "Pending Review"
    return "New"


def case_view(st, c):
    evs = [st["evidence"][e] for e in all_evidence_ids(st, c)]
    own = [e for e in evs if e["case_id"] == c["id"]]          # counts use this case's own evidence only (P0-C2)
    analysed = [e for e in own if e["analysed_at"]]
    decided = [e for e in analysed if e["decision"]]
    status = case_status(st, c)
    r = active_case_run(st, c["id"])
    label = status
    if r:
        label = {"queued": "Queued", "running": "Analysing", "paused": "Paused"}[r["state"]]
    elif status != "Closed" and (c.get("awaiting") or (status == "Pending Review" and any(
            e["decision"] and e["decision"]["value"] == NEEDS_MORE for e in evs))):
        label = "Needs evidence"          # Awaiting Additional Evidence is a flag, not a status (BU-05)
    return {
        **c, "status": status, "label": label,
        "total": len(own), "inherited": len(evs) - len(own), "analysed": len(analysed),
        "pending_analysis": len(own) - len(analysed), "reviewed": len(decided), "pending_review": len(analysed) - len(decided),
        "last_evidence_added": max((e["added_at"] for e in own), default=None),
        "evidence": [{**e, "result": result_of(e), "inherited": e["case_id"] != c["id"]} for e in evs],
        "runs": case_runs(st, c["id"]), "active_run": r, "awaiting": bool(c.get("awaiting")),
        "decided_by": "Demo Investigator" if c.get("closed") else None,
        "undecided": [e for e in evs if not e["decision"] or e["decision"]["value"] == NEEDS_MORE],
        "steps_off": steps_off(c["closed"], own, any(e["analysed_at"] for e in evs),
                               any(e["decision"] and e["decision"]["value"] == NEEDS_MORE for e in evs)),
    }


def steps_off(closed, has_images, any_analysed, needs_more):
    """UB-10 (decided 23 Dec): the Workflow steps that can't be used yet, and why. Same rules as sentinel/web.py."""
    rules = ((1, closed, "Closed case: reopen it from the case dashboard"), (2, not has_images, "No images yet: upload evidence first"),
             (3, not any_analysed, "Nothing analysed yet"), (4, not needs_more, "No evidence requested"),
             (5, not any_analysed, "Nothing analysed yet"))
    return {n: why for n, off, why in rules if off}


def chip_class(label):
    return {"New": "new", "Pending Analysis": "analysis", "Analysing": "analysis", "Queued": "analysis",
            "Paused": "analysis", "Waiting": "analysis", "Pending Review": "review", "Needs evidence": "review", "Closed": "closed",
            "Decided": "closed"}.get(label, "new")


def outcome_class(outcome):
    return {"No Strong Signal": "clear", "Flag for Review": "flag", "Inconclusive": "uncertain"}.get(outcome, "")


@app.template_filter("when")
def when(ts):
    return datetime.fromtimestamp(ts, IST).strftime("%d %b %Y, %H:%M") if ts else "—"


@app.template_filter("evid")
def evid(key, short=False, case=None):
    """BE-11: an Evidence ID is always shown with its Case ID ("CASE-001 / EV-001"); short gives "EV-001"."""
    if not key:
        return key
    cid, _, label = str(key).rpartition(".")
    cid = cid or case
    return label if short or not cid else f"{cid} / {label}"


@app.template_filter("size")
def size(n):
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{n / 1024:.0f} KB"


@app.template_filter("pct")
def pct(v):
    return "—" if v is None else f"{round(v * 100)}%"


def statusbar(st):
    r = running_run(st)
    waiting = sum(1 for x in st["runs"].values() if x["state"] == "queued")
    if not r:
        return {"text": "Status: Ready  ·  Models: simulated in this demo  ·  Analysis runs on the demo server", "url": None}
    done = sum(1 for e in r["evidence_ids"] if st["evidence"][e]["analysed_at"])
    text = f"Status: Analysing {r['case_id']}  ·  {done} of {len(r['evidence_ids'])} images"
    if waiting:
        text += f"  ·  {waiting} waiting"
    return {"text": text, "url": url_for("w06", cid=r["case_id"]), "after": "Models: simulated in this demo"}


@app.context_processor
def helpers():
    return {"chip_class": chip_class, "outcome_class": outcome_class, "STATUSES": STATUSES, "STAGES": STAGES,
            "statusbar": statusbar(g.state) if hasattr(g, "state") else None,
            "has_cases": bool(g.state["cases"]) if hasattr(g, "state") else True,
            "public_url": os.environ.get("PUBLIC_URL", "")}


# ---------------------------------------------------------------- search (Q18)

def id_match(cid, q):
    """Case IDs match loosely: CASE-004, case4, 004 and 4 all find CASE-004."""
    digits = re.sub(r"\D", "", q)
    letters = re.sub(r"[^a-z]", "", q.lower())
    return bool(digits) and letters in ("", "c", "ca", "cas", "case") and int(digits) == int(cid.split("-")[1])


def matches(st, c, q):
    q = q.strip()
    if not q:
        return True
    if q.lower() in c["title"].lower() or id_match(c["id"], q):
        return True
    return bool(c.get("parent")) and id_match(c["parent"], q)  # a parent's ID also finds its child cases


def deleted_matches(st, q):
    """BU-15: searching a deleted case's ID says when and by whom it was deleted."""
    return [{"id": c["id"], "at": c["deleted_at"], "by": c.get("deleted_by")} for c in st["cases"].values()
            if c.get("deleted_at") and q.strip() and id_match(c["id"], q.strip())]


def all_cases(st):
    return [case_view(st, c) for c in st["cases"].values() if not c.get("deleted_at")]   # BU-15


# ---------------------------------------------------------------- pages: case entry (C0)

@app.get("/")
def w01():
    st = g.state
    q = request.args.get("q", "")
    cases = sorted(all_cases(st), key=lambda c: c["updated_at"], reverse=True)
    results = [c for c in cases if matches(st, c, q)] if q else None
    return render_template("w01.html", screen="W01", recent=cases[:4], total=len(cases), q=q, deleted=deleted_matches(st, q),
                           results=results, new_case=request.args.get("new") == "1", case=None)


@app.get("/cases")
def w01a():
    st = g.state
    if not st["cases"]:  # All cases stays hidden until the first case exists (canvas, 22 Dec 2026)
        return redirect(url_for("w01"))
    q = request.args.get("q", "")
    status = request.args.get("status", "")
    sort = request.args.get("sort", "updated")
    matched = [c for c in all_cases(st) if matches(st, c, q)]
    counts = {s: sum(1 for c in matched if c["status"] == s) for s in STATUSES}
    awaiting = sum(1 for c in matched if c.get("awaiting"))
    cases = ([c for c in matched if c["status"] == status] if status in STATUSES else
             [c for c in matched if c.get("awaiting")] if status == "awaiting" else matched)
    key, rev = {"updated": ("updated_at", True), "created": ("created_at", True), "id": ("id", False)}.get(
        sort, ("updated_at", True))
    cases.sort(key=lambda c: c[key], reverse=rev)
    return render_template("w01a.html", screen="W01a", cases=cases, counts=counts, total=len(matched), awaiting=awaiting,
                           all_total=len(st["cases"]), q=q, status=status, sort=sort,
                           new_case=request.args.get("new") == "1", case=None)


@app.get("/cases/<cid>")
def w02(cid):
    c = case_view(g.state, get_case(cid))
    screen = "W04" if not c["total"] and not c["inherited"] else ("W02a" if request.args.get("reopen") and c["closed"] else
                                                                 "W02b" if request.args.get("delete") and c["closed"] else "W02")
    c["children"] = [k for k in c.get("children", []) if not g.state["cases"][k].get("deleted_at")]
    return render_template("w02.html", screen=screen, case=c, can_start=bool(not c["closed"] and cancelled_run(g.state, c["id"])), created=request.args.get("created") == "1",
                           reopen=screen == "W02a", delete=screen == "W02b",
                           show_history=request.args.get("history") == "1", step=None)


# ---------------------------------------------------------------- pages: workflow steps (C1 to C5)

@app.get("/cases/<cid>/upload")
def w05(cid):
    st = g.state
    c = case_view(st, get_case(cid))
    if c["closed"]:
        return redirect(url_for("w02", cid=c["id"], reopen=1))
    busy = running_run(st)
    busy_view = None
    if busy and busy["case_id"] != c["id"]:
        busy_view = {"case_id": busy["case_id"], "total": len(busy["evidence_ids"]),
                     "done": sum(1 for e in busy["evidence_ids"] if st["evidence"][e]["analysed_at"])}
    back = request.args.get("back") or url_for("w02", cid=c["id"])
    if not back.startswith("/"):
        back = url_for("w02", cid=c["id"])
    rf = request.args.get("requested_for")
    target = next((e for e in c["evidence"] if e["id"] == rf and not e["inherited"]), None) if rf else None
    requested = None
    if target:
        requested = {"id": target["id"], "name": target["name"], "format": ALLOWED_TYPES.get(target["type"], "JPEG"),
                     "size": target["size"], "width": target.get("width"), "height": target.get("height"),
                     "image_url": None, "needs": (target["request"] or {}).get("needs", []),
                     "at": (target["request"] or {}).get("at") or (target["decision"] or {}).get("at"),
                     "why": (target["decision"] or {}).get("note", "")}
    return render_template("w05.html", screen="W05", case=c, step=1, busy=busy_view, back=back, requested=requested,
                           allowed=" , ".join(ALLOWED_TYPES.values()), max_mb=MAX_BYTES // 1048576)


@app.get("/cases/<cid>/analysis")
def w06(cid):
    st = g.state
    c = case_view(st, get_case(cid))
    runs = c["runs"]
    r = next((x for x in runs if x["id"] == request.args.get("run")), runs[0] if runs else None)
    rv = run_view(st, r)
    screen = "W06" if rv and rv["just_started"] else "W07"
    tpl = "_analysis_panel.html" if request.args.get("partial") else "w06.html"
    return render_template(tpl, screen=screen, case=c, run=rv, step=2)


@app.get("/cases/<cid>/review")
def w08(cid):
    st = g.state
    c = case_view(st, get_case(cid))
    analysed = [e for e in c["evidence"] if e["result"]]
    selected = next((e for e in analysed if e["id"] == request.args.get("e")), None)
    if not selected and analysed:   # phase 4: in confirm order, from the first image without a decision
        selected = next((e for e in analysed if not e["decision"]), None) or next(
            (e for e in analysed if e["decision"]["value"] == NEEDS_MORE), analysed[0])
    position = None
    if selected:
        ids = [e["id"] for e in c["evidence"]]
        position = {"index": ids.index(selected["id"]) + 1, "total": len(ids)}
    idx = analysed.index(selected) if selected else 0
    return render_template("w08.html", screen="W08", case=c, analysed=analysed, selected=selected, step=3,
                           position=position, outcomes=OUTCOMES, prev=analysed[idx - 1] if idx > 0 else None,
                           finalise=request.args.get("finalise") == "1" and not c["closed"],
                           next=analysed[idx + 1] if selected and idx + 1 < len(analysed) else None)


@app.get("/cases/<cid>/notes")
def w09(cid):
    c = case_view(g.state, get_case(cid))
    need = [e for e in c["evidence"] if e["decision"] and e["decision"]["value"] == NEEDS_MORE]
    selected = next((e for e in need if e["id"] == request.args.get("e")), need[0] if need else None)
    newer = []
    if selected:
        newer = [e for e in c["evidence"] if e.get("requested_for") == selected["id"]]
    return render_template("w09.html", screen="W09", case=c, need=need, selected=selected, newer=newer,
                           needs=EVIDENCE_NEEDS, step=4, status_note=NEEDS_MORE if selected else None)


@app.get("/cases/<cid>/report")
def w10(cid):
    c = case_view(g.state, get_case(cid))
    return render_template("w10.html", screen="W10", case=c, step=5, outcomes=OUTCOMES, models=MODELS,
                           generated=time.time())


@app.get("/cases/<cid>/report/print")
def report_print(cid):
    c = case_view(g.state, get_case(cid))
    return render_template("report_print.html", case=c, models=MODELS, generated=time.time())


@app.get("/settings")
def settings():
    # W01b (read-only). Values describe this hosted demo as it really runs; nothing is typed in.
    st = g.state
    device = [("Case data stored in", "One DynamoDB item holding the demo's state"),
              ("Images stored", "None: only each file's name, size, type and SHA-256"),
              ("Cases", str(len(st["cases"]))),
              ("Evidence images", str(len(st["evidence"]))),
              ("Runs at", request.host),
              ("Investigator", "Demo Investigator (placeholder)")]
    about = ["Sentinel Vision  ·  hosted prototype with a dummy backend",
             "This demo simulates analysis on the server from each file's hash; the real app runs it on the investigator's laptop.",
             "Screening results support the investigator's judgement; they don't prove manipulation."]
    return render_template("settings.html", screen="Settings", models=MODELS, case=None, device=device, about=about,
                           models_loaded=False, demo=True,
                           model_states={r: "Simulated in this demo (not loaded)" for _, r, _ in MODELS},
                           model_status="Not loaded in this demo: results are simulated, not produced by these models.")


# ---------------------------------------------------------------- dummy API

def body():
    return request.get_json(silent=True) or {}


@app.get("/api/cases")
def api_cases():
    st = g.state
    q = request.args.get("q", "")
    return jsonify([{k: c[k] for k in ("id", "title", "status", "label", "total", "updated_at")}
                    for c in all_cases(st) if matches(st, c, q)])


@app.post("/api/cases")
def api_create_case():
    st, data = g.state, body()
    title = (data.get("title") or "").strip()
    if not title:
        return jsonify(error="Enter a case title."), 400
    cid = f"CASE-{st['next_case']:03d}"
    st["next_case"] += 1
    st["cases"][cid] = store.new_case(cid, title[:120], (data.get("description") or "").strip()[:1000], time.time())
    g.dirty = True
    return jsonify(id=cid, url=url_for("w02", cid=cid, created=1))


@app.post("/api/cases/<cid>/reopen")
def api_reopen(cid):
    st, data = g.state, body()
    c = get_case(cid)
    if not c["closed"]:
        return jsonify(error="This case is not closed."), 400
    if data.get("mode") not in ("continue", "child") or not data.get("statement") \
            or (data.get("confirm") or "").strip() != c["id"]:
        return jsonify(error="Choose an option, tick the statement and type the Case ID exactly."), 400
    now = time.time()
    if data["mode"] == "continue":
        c["closed"] = False
        touch(c, "Case reopened to continue in this case (confirmed by typing the Case ID)", now)
        return jsonify(url=url_for("w05", cid=c["id"], back=url_for("w02", cid=c["id"])))
    child_id = f"CASE-{st['next_case']:03d}"
    st["next_case"] += 1
    st["cases"][child_id] = store.new_case(child_id, c["title"], c["description"], now, parent=c["id"])
    c["children"].append(child_id)
    touch(c, f"Child case {child_id} started (confirmed by typing the Case ID). This case stays Closed", now)
    return jsonify(url=url_for("w05", cid=child_id, back=url_for("w02", cid=child_id)))


@app.post("/api/cases/<cid>/files/check")
def api_check_files(cid):
    """Dummy intake checks (P1 File validation): type, size, opens correctly, duplicate."""
    st, c = g.state, get_case(cid)
    known = {st["evidence"][e]["sha256"]: e for e in all_evidence_ids(st, c)}
    seen, out = {}, []
    for f in body().get("files", []):
        sha, problem = f.get("sha256", ""), None
        if f.get("type") not in ALLOWED_TYPES:
            problem = "Not supported"
        elif not 0 < f.get("size", 0) <= MAX_BYTES:
            problem = "Larger than 20 MB"
        elif not f.get("decodable"):
            problem = "Damaged or not an image"
        elif sha in known:
            problem = f"Already in this case as {known[sha]}"
        elif sha in seen:
            problem = f"Same file as {seen[sha]}"
        seen.setdefault(sha, f.get("name"))
        out.append({"key": f.get("key"), "ok": problem is None, "problem": problem,
                    "format": ALLOWED_TYPES.get(f.get("type"), (f.get("type") or "Unknown").split("/")[-1].upper())})
    return jsonify(results=out)


@app.post("/api/cases/<cid>/confirm")
def api_confirm(cid):
    """One confirm covers the whole batch (Q7). Evidence IDs and SHA-256 are assigned here (Q13)."""
    st, c = g.state, get_case(cid)
    if c["closed"]:
        return jsonify(error="Reopen the case before adding evidence."), 400
    files = body().get("files", [])
    if not files:
        return jsonify(error="Add at least one image."), 400
    rf = body().get("requested_for")
    if rf not in c["evidence_ids"]:
        rf = None                                   # same case only, never across cases (P2-C)
    now = time.time()
    rid = f"RUN-{st['next_run']:04d}"
    st["next_run"] += 1
    ids = []
    for f in files:
        eid = f"EV-{st['next_ev']:03d}"
        st["next_ev"] += 1
        st["evidence"][eid] = {"id": eid, "case_id": c["id"], "name": str(f.get("name"))[:200],
                               "type": f.get("type"), "size": int(f.get("size", 0)), "width": f.get("width"),
                               "height": f.get("height"), "sha256": f.get("sha256"), "added_at": now,
                               "run_id": rid, "analysed_at": None, "decision": None, "request": None,
                               "requested_for": rf}
        c["evidence_ids"].append(eid)
        ids.append(eid)
    busy = running_run(st)
    st["runs"][rid] = {"id": rid, "case_id": c["id"], "evidence_ids": ids, "state": "queued", "queued_at": now,
                       "queue_key": [1, now], "start_at": None, "base": 0, "pause_at": None, "paused_after": None}
    c["awaiting"] = False
    label = f"{ids[0]} to {ids[-1]}" if len(ids) > 1 else ids[0]
    touch(c, f"{len(ids)} image{'s' * (len(ids) != 1)} confirmed ({label})"
             + (f"; queued behind {busy['case_id']}" if busy else ""), now)
    tick(st, now)
    return jsonify(evidence_ids=ids, queued=bool(busy), url=url_for("w06", cid=c["id"]))


@app.get("/api/status")
def api_status():
    return jsonify(statusbar(g.state))


@app.post("/api/cases/<cid>/run/<action>")
def api_run_action(cid, action):
    st = g.state
    c = get_case(cid)
    r = active_case_run(st, c["id"])
    now = time.time()
    if r and action == "pause" and r["state"] == "running":
        done = r["base"] + int((now - r["start_at"]) // spi())
        r["pause_at"] = min(len(r["evidence_ids"]), done + 1)
        touch(c, "Pause requested: stops after the current image", now)
    elif r and action == "resume" and r["state"] == "paused":
        r["state"], r["queue_key"], r["queued_at"] = "queued", [0, now], now
        touch(c, "Analysis resumed: next in line", now)
    elif r and action == "cancel":                       # BU-16; r is queued, running or paused here
        r["state"] = "removed"
        touch(c, "Analysis cancelled. Evidence and Evidence IDs kept", now)
    elif action == "start" and not r and cancelled_run(st, c["id"]):
        r = cancelled_run(st, c["id"])
        r["state"], r["queue_key"], r["queued_at"], r["pause_at"] = "queued", [1, now], now, None
        r["base"] = sum(1 for e in r["evidence_ids"] if st["evidence"][e]["analysed_at"])
        touch(c, "Analysis queued again", now)
    elif action == "keep" and r:
        touch(c, "Left the case; analysis kept running in the background", now)
    else:
        return jsonify(error=f"Cannot {action} this analysis now."), 400
    tick(st, now)
    return jsonify(ok=True)


def undecided(st, c):
    """No decision yet, or the newest is Additional evidence requested (phase 5, decided 22 Dec)."""
    return [e for e in (st["evidence"][x] for x in all_evidence_ids(st, c))
            if not e["decision"] or e["decision"]["value"] == NEEDS_MORE]


@app.post("/api/evidence/<eid>/decision")
def api_decision(eid):
    """W08 Save decision: one image. It never closes the case; Finalise case is its own action (BU-01)."""
    st, data = g.state, body()
    ev = st["evidence"].get(eid) or abort(404)
    c = st["cases"][ev["case_id"]]
    value, note = data.get("value"), (data.get("note") or "")[:2000]
    if value not in OUTCOMES + [NEEDS_MORE]:
        return jsonify(error="Choose a decision."), 400
    if c["closed"] or not ev["analysed_at"]:
        return jsonify(error="Only analysed images in an open case can be decided."), 400
    now = time.time()
    ev["decision"] = {"value": value, "note": note, "at": now}
    touch(c, f"Decision on {c['id']} / {eid}: {value}", now)
    left = undecided(st, c)
    if value == NEEDS_MORE:
        return jsonify(remaining=len(left), url=url_for("w09", cid=c["id"], e=eid))
    ready = [e for e in left if e["analysed_at"] and e["id"] != eid]
    nxt = next((e for e in ready if not e["decision"]), ready[0] if ready else None)
    return jsonify(remaining=len(left), url=url_for("w08", cid=c["id"], e=nxt["id"] if nxt else eid))


@app.post("/api/evidence/<eid>/retry")
def api_retry(eid):
    g.state["evidence"].get(eid) or abort(404)
    return jsonify(error="Only a failed image can be retried."), 400


@app.post("/api/evidence/<eid>/request")
def api_request(eid):
    st, data = g.state, body()
    ev = st["evidence"].get(eid) or abort(404)
    c = st["cases"][ev["case_id"]]
    needs = [n for n in data.get("needs", []) if n in EVIDENCE_NEEDS]
    other = (data.get("other") or "").strip()[:300]
    ev["request"] = {"needs": needs + ([f"Other: {other}"] if other else []), "at": time.time()}
    c["awaiting"] = True                  # saving a request flags the case (phase 5, BU-05)
    if data.get("awaiting"):
        touch(c, f"Saved as Awaiting Additional Evidence for {eid}")
        return jsonify(url=url_for("w02", cid=c["id"]))
    touch(c, f"Evidence requested for {eid}")
    return jsonify(ok=True)


@app.post("/api/cases/<cid>/delete")
def api_delete(cid):
    """W02b: delete a Closed case with no child case, by hand (BU-15)."""
    st, data = g.state, body()
    c = get_case(cid)
    if c.get("deleted_at"):
        return jsonify(error=f"{c['id']} was already deleted."), 400
    if not c["closed"]:
        return jsonify(error="Only a Closed case can be deleted. Record its final decision first."), 400
    kids = [k for k in c.get("children", []) if not st["cases"][k].get("deleted_at")]
    if kids:
        return jsonify(error=f"Not available while the case has a child case ({', '.join(kids)}): its child links to these images."), 400
    if not data.get("statement") or data.get("confirm") != c["id"]:
        return jsonify(error=f"Tick the statement and type {c['id']} exactly to confirm."), 400
    listed = "; ".join(f"{e} SHA-256 {st['evidence'][e]['sha256']}" for e in c["evidence_ids"] if e in st["evidence"])
    for e in c["evidence_ids"]:
        st["evidence"].pop(e, None)
    st["runs"] = {k: r for k, r in st["runs"].items() if r["case_id"] != c["id"]}
    n, c["evidence_ids"] = len(c["evidence_ids"]), []
    c.update(deleted_at=time.time(), deleted_by="Demo Investigator", awaiting=False)
    touch(c, f"Case deleted for good: {n} image{'s' * (n != 1)} and their results and decisions ({listed or 'no images'})")
    return jsonify(url=url_for("w01"), deleted=n)


@app.post("/api/cases/<cid>/close")
def api_close(cid):
    st, data = g.state, body()
    c = get_case(cid)
    if data.get("final_decision") not in OUTCOMES:
        return jsonify(error="Choose a final decision."), 400
    if case_status(st, c) == "Pending Analysis":
        return jsonify(error="Wait for the analysis to finish first."), 400
    left = undecided(st, c)
    if data["final_decision"] == "No Further Action" and left:   # UB-02 (BU-01); W08 lists them
        return jsonify(error=f"Not available yet: {len(left)} image{'s' * (len(left) != 1)} still "
                             f"need{'s' * (len(left) == 1)} a decision ({'; '.join(e['id'] for e in left)})."), 400
    now = time.time()
    c.update(closed=True, awaiting=False, final_decision=data["final_decision"], final_note=(data.get("note") or "")[:2000],
             decided_at=now)
    touch(c, f"Final decision recorded: {data['final_decision']}. Case closed", now)
    return jsonify(url=url_for("w10", cid=c["id"]))


@app.get("/api/evidence/<eid>/report")
def api_image_report(eid):
    ev = g.state["evidence"].get(eid) or abort(404)
    iso = lambda ts: datetime.fromtimestamp(ts, IST).isoformat(timespec="seconds") if ts else None
    rep = {"generated_at": datetime.now(IST).isoformat(timespec="seconds"),
           "note": "Prototype report with sample screening results. Not evidence.",
           "case_id": ev["case_id"], "evidence_id": eid, "file": ev["name"], "sha256": ev["sha256"],
           "size_bytes": ev["size"], "received_at": iso(ev["added_at"]), "requested_for": ev.get("requested_for"),
           "screening": result_of(ev), "decision": ev["decision"], "evidence_request": ev["request"]}
    touch(g.state["cases"][ev["case_id"]], f"Image report exported for {eid} (JSON)")
    return Response(json.dumps(rep, indent=2), mimetype="application/json",
                    headers={"Content-Disposition": f"attachment; filename={eid}-report.json"})


@app.get("/api/cases/<cid>/report")
def api_report(cid):
    c = case_view(g.state, get_case(cid))
    iso = lambda ts: datetime.fromtimestamp(ts, IST).isoformat(timespec="seconds") if ts else None
    report = {
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"),
        "note": "Prototype report with sample screening results. Not evidence.",
        "case": {"id": c["id"], "title": c["title"], "description": c["description"], "status": c["status"],
                 "parent": c["parent"], "children": c["children"], "created_at": iso(c["created_at"]),
                 "final_decision": c["final_decision"], "final_note": c["final_note"], "decided_at": iso(c["decided_at"])},
        "evidence": [{"evidence_id": e["id"], "file": e["name"], "sha256": e["sha256"], "size_bytes": e["size"],
                      "received_at": iso(e["added_at"]), "inherited_from_parent": e["inherited"],
                      "screening": e["result"], "decision": e["decision"], "evidence_requested": e["request"]}
                     for e in c["evidence"]],
        "history": [{"at": iso(h["at"]), "event": h["text"]} for h in c["history"]],
        "models_credited": [{"name": n, "huggingface": r} for n, r, _ in MODELS],
    }
    return Response(json.dumps(report, indent=2), mimetype="application/json",
                    headers={"Content-Disposition": f"attachment; filename={c['id']}-report.json"})


@app.post("/api/reset")
def api_reset():
    g.state = store.seed()
    g.dirty = True
    return jsonify(url=url_for("w01"))


@app.get("/favicon.ico")
def favicon():
    return send_from_directory(app.static_folder, "brand/favicon.ico", mimetype="image/vnd.microsoft.icon", max_age=86400)


@app.get("/manifest.webmanifest")
def manifest():
    return send_from_directory(app.static_folder, "manifest.webmanifest", mimetype="application/manifest+json", max_age=3600)


@app.errorhandler(404)
def not_found(_):
    if request.path.startswith("/api/"):
        return jsonify(error="Not found."), 404
    return render_template("404.html", screen="404", case=None), 404


@app.get("/healthz")
def healthz():
    return "ok"


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8765, debug=True)
