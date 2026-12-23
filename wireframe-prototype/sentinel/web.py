"""Flask app for the local Sentinel Vision build: the wireframe screens on top of the real backend.

Runs offline at 127.0.0.1:8765 (decided stack: Python, Flask + Jinja, SQLite). It uses the same
templates and static files as the hosted prototype; only the data behind them is real.
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, Response, abort, jsonify, redirect, render_template, request, send_file, send_from_directory, url_for

from . import db, exam
from .screening import STAGES
from .service import ACTOR, DECISIONS, FINAL_DECISIONS, NOT_REVIEWED, REQUEST_ITEMS, Backend, Invalid, ev_full, ev_label

IST = timezone(timedelta(hours=5, minutes=30))
HERE = Path(__file__).resolve().parent.parent
STATUSES = ["New", "Pending Analysis", "Pending Review", "Closed"]
NEEDS_MORE = DECISIONS[2]


def steps_off(closed, has_images, any_analysed, needs_more):
    """UB-10 (decided 23 Dec, UX C0-I): the Workflow steps that can't be used yet, by number, and why."""
    off = {}
    if closed:
        off[1] = "Closed case: reopen it from the case dashboard"
    if not has_images:
        off[2] = "No images yet: upload evidence first"
    if not any_analysed:
        off[3] = off[5] = "Nothing analysed yet"
    if not needs_more:
        off[4] = "No evidence requested"
    return off


def create_app(data_dir, engine=None, start_worker=True):
    app = Flask(__name__, template_folder=str(HERE / "templates"), static_folder=str(HERE / "static"))
    app.config["MAX_CONTENT_LENGTH"] = 21 * 1024 * 1024
    be = Backend(data_dir, engine)
    app.extensions["sentinel"] = be
    if start_worker:
        be.start_worker()

    @app.before_request
    def same_site_only():
        """Another website open in the same browser must not be able to change a case."""
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return None
        site = request.headers.get("Sec-Fetch-Site")
        origin = request.headers.get("Origin")
        foreign = site not in ("same-origin", "none") if site else bool(origin) and urlsplit(origin).netloc != request.host
        return (jsonify(error="This request came from another website, so it was refused."), 403) if foreign else None

    # -------------------------------------------------------------- view models for the templates

    def ev_view(e, cid):
        o = be.outcome_of(e["id"])
        obs = be.observation(e["id"])
        d = be.latest_decision(e["id"], cid)
        r = be.latest_request(e["id"])
        inherited = e["case_id"] != cid
        origin = be.latest_decision(e["id"], e["case_id"]) if inherited else None
        result = None
        if o:
            models = obs["models"] if obs else []
            diagnostics = obs["diagnostics"] if obs else {}
            agreement = (obs or {}).get("details", {}).get("agreement")
            measured = lambda v: "unavailable" if v is None else round(v, 2)      # never shown as zero
            plots = be.plot_names(e["id"])
            result = {
                "outcome": o["outcome"], "why": o["reason"], "strength": o["strength"],
                "checks": (obs or {}).get("details", {}).get("checks"),
                "combined": round(o["combined"] * 100) if o["combined"] is not None else "—", "value": o["combined"],
                "quality": (obs or {}).get("details", {}).get("quality"),
                "scan_time": round(obs["elapsed_seconds"], 1) if obs else "—",
                "face_found": bool(obs and obs["face"].get("found")),
                "ela": measured(diagnostics.get("ela_mean")) if obs else "—",
                "noise": measured(diagnostics.get("blur_mismatch")) if obs else "—",
                "exif": "; ".join(json.loads(e["flags_json"])) or "No metadata warnings",
                "agree": agreement["status"] == "agree" if agreement else len({m["vote"] for m in models}) <= 1,
                "spread": agreement["spread"] if agreement else None,
                "plots": {n: url_for("evidence_plot", eid=e["id"], name=n) for n in plots},
                "models": [{"name": m["name"], "repo": m["model"], "weighted": m["score"], "vote": m["vote"],
                            "revision": m.get("revision"), "check": m.get("check"),
                            "views": {short: m.get("views", {}).get(long) for short, long in     # saved by version 0.1
                                      (("full", "Full"), ("face", "Face"), ("mirror", "Mirrored"))}} for m in models],
                "limitations": [l["text"] for l in (obs or {}).get("limitations", [])],
            }
        return {"id": e["id"], "case_id": e["case_id"], "name": e["original_name"], "size": e["size_bytes"],
                "width": e["width"], "height": e["height"], "sha256": e["sha256"], "format": e["format"],
                "added_at": db.to_epoch(e["added_at"]), "analysed_at": db.to_epoch(e["finished_at"]),
                "status": e["queue_status"], "stage": e["stage"], "failure": e["failure"],
                "inherited": inherited, "requested_for": e["requested_for"], "run_id": None,
                "label": ev_full(e["id"], e["case_id"]), "short": ev_label(e["id"]),
                "exif": "; ".join(json.loads(e["flags_json"])) or "No metadata warnings",
                "origin_decision": {"case_id": e["case_id"], "value": origin["value"], "at": db.to_epoch(origin["decided_at"])}
                                   if origin else None,
                "image_url": url_for("evidence_image", eid=e["id"]), "result": result,
                "decision": {"value": d["value"], "note": d["note"], "by": d["actor"], "at": db.to_epoch(d["decided_at"])} if d else None,
                "request": {"needs": json.loads(r["items_json"]) + ([f"Other: {r['other']}"] if r["other"] else []),
                            "at": db.to_epoch(r["requested_at"])} if r else None}

    def case_view(cid, full=True):
        row = be.case(cid)
        status = be.status(cid)
        evs = be.lineage_evidence(cid)
        own_active = [e for e in evs if e["case_id"] == cid and e["queue_status"] in ("queued", "screening", "paused")]
        label = status
        if any(e["queue_status"] == "screening" for e in own_active):
            label = "Analysing"
        elif any(e["queue_status"] == "queued" for e in own_active):
            label = "Waiting" if be.waiting_for_models() else "Queued"
        elif any(e["queue_status"] == "paused" for e in own_active):
            label = "Paused"
        views = [ev_view(e, cid) for e in evs] if full else []
        own = [e for e in evs if e["case_id"] == cid]          # counts use this case's own evidence only (P0-C2)
        decided = sum(1 for e in own if be.latest_decision(e["id"], cid))
        # Undecided: no decision yet, or the newest is Additional evidence requested (phase 5, decided 22 Dec).
        undecided = [v for v in views if not v["decision"] or v["decision"]["value"] == NEEDS_MORE] if full else []
        analysed = sum(1 for e in own if e["queue_status"] == "screened")
        if status != "Closed" and (row["awaiting"] or (status == "Pending Review" and any(
                v["decision"] and v["decision"]["value"] == NEEDS_MORE for v in views))):
            label = "Needs evidence"          # Awaiting Additional Evidence is a flag, not a status (BU-05)
        history = [{"at": db.to_epoch(h["at"]), "text": h["detail"], "actor": h["actor"]}
                   for h in be.conn.execute("SELECT * FROM history WHERE case_id = ? ORDER BY id", (cid,))]
        paused = [e for e in own_active if e["queue_status"] == "paused"]
        closed_by = be.conn.execute("SELECT actor FROM history WHERE case_id = ? AND action = 'case_closed' ORDER BY id DESC LIMIT 1",
                                    (cid,)).fetchone() if row["closed"] else None
        return {"id": row["id"], "title": row["title"], "description": row["description"], "parent": row["parent_id"],
                "children": be.children(cid), "created_at": db.to_epoch(row["created_at"]),
                "updated_at": db.to_epoch(be.last_updated(cid)), "closed": bool(row["closed"]),
                "final_decision": row["final_decision"], "final_note": row["final_note"],
                "decided_at": db.to_epoch(row["decided_at"]), "notes": row["notes"], "status": status, "label": label,
                "decided_by": closed_by["actor"] if closed_by else None,
                "total": len(own), "analysed": analysed, "reviewed": decided, "inherited": len(evs) - len(own),
                "pending_review": sum(1 for e in own if e["queue_status"] in ("screened", "failed")) - decided,
                "last_evidence_added": max((db.to_epoch(e["added_at"]) for e in own), default=None),
                "evidence": views, "history": history, "runs": [], "awaiting": bool(row["awaiting"]),
                "steps_off": steps_off(bool(row["closed"]), bool(own), any(e["queue_status"] in ("screened", "failed") for e in evs),
                                       any(v["decision"] and v["decision"]["value"] == NEEDS_MORE for v in views)),
                "question": be.question(cid), "undecided": undecided, "not_reviewed": NOT_REVIEWED,
                "active_run": {"state": "paused"} if paused and len(paused) == len(own_active) else None}

    def with_exam(e, cid):
        """Add the examination to one image: file checks, points for and against, checklist, copies, second review."""
        e["exam"] = be.exam(e["id"], cid)
        if e["exam"]["checklist_at"]:
            e["exam"]["checklist_at"] = when(db.to_epoch(e["exam"]["checklist_at"]))
        e["plots"] = {n: url_for("evidence_plot", eid=e["id"], name=n) for n in be.plot_names(e["id"])}
        return e

    def report_view(c):
        for e in c["evidence"]:
            with_exam(e, c["id"])
        return {"case": c, "models": [(name, repo, w) for repo, name, w in be.engine.models], "generated": time.time(),
                "pending": be.pending_work(c["id"]), "needs_outside": exam.NEEDS_OUTSIDE, "thresholds": be.engine.thresholds(),
                "versions": [{**v, "at": db.to_epoch(v["created_at"])} for v in be.final_reports(c["id"])]}

    def cancel_text(done, total, current, images):
        """W07b: what Cancel analysis does to this case now. None when there is nothing to cancel."""
        if not images:
            return None
        names = (images[0] if len(images) == 1 else f"The {len(images)} images not finished" if len(images) > 4
                 else ", ".join(images[:-1]) + f" and {images[-1]}")
        return (f"{done} of {total} images done. " + (f"{current} is being screened: it stops now and nothing from it is saved. " if current else "")
                + f"{names} become{'s' * (len(images) == 1)} Not analysed" + ("; saved results stay." if done else ".")
                + " Start analysis puts " + ("it" if len(images) == 1 else "them") + " back in the queue later.")

    def analysis_view(cid):
        """W06/W07 without runs: the images confirmed last, plus any still waiting, in queue order."""
        own = [e for e in be.lineage_evidence(cid) if e["case_id"] == cid]
        if not own:
            return None
        latest = max(e["added_at"] for e in own)
        shown = sorted([e for e in own if e["added_at"] == latest or e["queue_status"] in ("queued", "screening", "paused", "removed")],
                       key=lambda e: e["seq"])
        states = {e["queue_status"] for e in shown}
        running = be.running_image()
        if "screening" in states:
            state = "running"
        elif "queued" in states and be.waiting_for_models():
            state = "waiting"                    # BU-12: nothing starts until the models are back
        elif "queued" in states:
            state = "running" if not running else "queued"
        elif "paused" in states:
            state = "paused"
        elif "removed" in states:
            state = "removed"
        else:
            state = "done"
        rows = []
        for e in shown:
            obs = be.observation(e["id"])
            face_skip = obs is not None and not obs["face"].get("found")
            s = e["queue_status"]
            failed_at = STAGES.index(e["failed_stage"]) if s == "failed" and e["failed_stage"] in STAGES else len(STAGES) - 1
            idx = len(STAGES) if s == "screened" else failed_at if s == "failed" else (
                STAGES.index(e["stage"]) if s == "screening" and e["stage"] in STAGES else -1)
            stages = []
            for k, name in enumerate(STAGES):
                st = "skipped" if (name == "Face" and face_skip and idx > k) else "done" if idx > k else "running" if idx == k else "waiting"
                stages.append({"name": name, "state": "failed" if s == "failed" and k == failed_at else st})
            lines = {"screened": ["Complete: results ready"], "failed": [f"Failed: {e['failure']}"],
                     "queued": ["Waiting for the screening models" if state == "waiting" else
                                "Waiting in the queue" if state == "queued" else "Queued"],
                     "paused": ["Paused: not started yet"], "removed": ["Not analysed: Start analysis puts it back in the queue"],
                     "screening": ["Stopping: nothing from this image will be saved"] if e["cancel_requested"] else
                                  [("Running: " + ("AI model inference" if e["stage"] == "AI models" else e["stage"] or STAGES[0]))
                                   + (f" ({be.stage_note(e['id'])})" if be.stage_note(e["id"]) else "")]}[s]
            if face_skip:
                lines.append("Limitation: no face found, so face-based checks were skipped")
            rows.append({"id": e["id"], "label": ev_label(e["id"]), "name": e["original_name"], "stages": stages,
                         "lines": lines, "ready": s in ("screened", "failed"), "failed": s == "failed"})
        done = sum(1 for e in shown if e["queue_status"] in ("screened", "failed"))
        ahead = None
        current = next((e for e in shown if e["queue_status"] == "screening"), None)
        stopping = bool(current and current["cancel_requested"])
        left_out = [ev_label(e["id"]) for e in shown if e["queue_status"] in ("queued", "paused") or (e is current and not stopping)]
        if state == "queued" and running:
            rc = running["case_id"]
            same = [e for e in be.lineage_evidence(rc) if e["case_id"] == rc and e["queue_status"] != "removed"]
            ahead = {"case_id": rc, "done": sum(1 for e in same if e["queue_status"] in ("screened", "failed")),
                     "total": len(same)}
        started = [db.to_epoch(e["started_at"]) for e in shown if e["started_at"]]
        finished_last = max((e for e in shown if e["finished_at"]), key=lambda e: e["finished_at"], default=None)
        # Q23 (BU-17): images left x the average time of the images already screened; none until the first finishes.
        timed = [db.to_epoch(e["finished_at"]) - db.to_epoch(e["started_at"]) for e in shown
                 if e["queue_status"] == "screened" and e["started_at"] and e["finished_at"]]
        left = (len(shown) - done) * (sum(timed) / len(timed)) / 60 if timed and done < len(shown) else None
        return {"cancel_text": cancel_text(done, len(shown), None if stopping or not current else ev_label(current["id"]), left_out),
                "stopping": stopping, "screening_now": ev_label(current["id"]) if current else None,
                "id": None, "case_id": cid, "state": state, "total": len(shown), "done": done,
                "percent": int(100 * done / len(shown)), "rows": rows, "ahead": ahead,
                "evidence_ids": [ev_label(e["id"]) for e in shown], "queued_at": db.to_epoch(latest),
                "start_at": min(started) if started else None,
                "paused_at": db.to_epoch(finished_last["finished_at"]) if finished_last else None,
                "paused_after": ev_label(finished_last["id"]) if finished_last else "—",
                "minutes_left": max(1, round(left)) if left is not None else None, "closed": bool(be.case(cid)["closed"]),
                "failed_model": be.self_test_state().get("failed") if state == "waiting" else None,
                "just_started": state == "running" and done == 0 and not any(e["queue_status"] == "screening" and e["stage"] not in (None, STAGES[0]) for e in shown),
                "label": {"queued": "Queued", "running": "Analysing", "paused": "Paused", "done": "Finished", "removed": "Not analysed",
                          "waiting": "Waiting"}[state]}

    def models_label():
        # Say what is really true of the engine in use (Settings shows the same).
        eng = be.engine
        if eng.simulated:
            return "Models: simulated (stub engine)"
        return "Models: available" if be.models_ready(be.READY_CHECK_SECONDS) else "Models: not available"

    def statusbar():
        r = be.running_image()
        if not r and be.waiting_for_models():    # BU-12: name the part that failed the self-test
            failed = be.self_test_state().get("failed")
            return {"text": "Status: Waiting  ·  Models: not available" + (f" ({failed} failed the self-test)" if failed else "")
                            + "  ·  checking every 30 s", "url": None}
        if not r:
            return {"text": f"Status: Ready  ·  {models_label()}  ·  Analysis runs on this device", "url": None}
        own = [e for e in be.lineage_evidence(r["case_id"]) if e["case_id"] == r["case_id"] and e["queue_status"] != "removed"]
        done = sum(1 for e in own if e["queue_status"] in ("screened", "failed"))
        waiting = be.waiting_count()
        text = f"Status: Analysing {r['case_id']}  ·  {done} of {len(own)} images" + (f"  ·  {waiting} waiting" if waiting else "")
        return {"text": text, "url": url_for("w06", cid=r["case_id"]), "after": models_label()}

    def chip_class(label):
        return {"New": "new", "Pending Analysis": "analysis", "Analysing": "analysis", "Queued": "analysis", "Paused": "analysis",
                "Waiting": "analysis",
                "Pending Review": "review", "Needs evidence": "review", "Closed": "closed", "Decided": "closed"}.get(label, "new")

    def outcome_class(o):
        return {"No Strong Signal": "clear", "Flag for Review": "flag", "Inconclusive": "uncertain"}.get(o, "")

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
        return "—" if v is None else f"{v:.2f}"       # a model value from 0 to 1, not a probability

    @app.context_processor
    def helpers():
        return {"chip_class": chip_class, "outcome_class": outcome_class, "STATUSES": STATUSES, "STAGES": STAGES,
                "statusbar": statusbar(), "mode": "local", "has_cases": bool(be.search()), "public_url": "",
                "simulated": be.engine.simulated, "exam_sources": exam.SOURCES, "exam_answers": exam.ANSWERS,
                "exam_checklist": exam.CHECKLIST, "exam_possibilities": exam.POSSIBILITIES,
                "banner": os.environ.get("SITE_BANNER") or f"Local build  ·  screening engine: {be.engine.name}"
                          + ("  ·  results are simulated until the real models are plugged in" if be.engine.simulated else "")}

    def get_case(cid):
        try:
            row = be.case(cid)
        except KeyError:
            abort(404)
        if row["deleted_at"]:          # BU-15: gone; W01's search says when and by whom it was deleted
            abort(redirect(url_for("w01", q=row["id"])))
        return case_view(row["id"])

    def deleted_view(q):
        return [{"id": r["id"], "at": db.to_epoch(r["deleted_at"]), "by": r["deleted_by"]} for r in be.deleted_matches(q)]

    def lists(q=""):
        out = []
        for r in be.search(q):
            v = case_view(r["id"], full=False)
            out.append(v)
        return out

    # -------------------------------------------------------------- pages

    @app.get("/")
    def w01():
        q = request.args.get("q", "")
        cases = sorted(lists(), key=lambda c: c["updated_at"] or 0, reverse=True)
        results = sorted(lists(q), key=lambda c: c["updated_at"] or 0, reverse=True) if q else None
        return render_template("w01.html", screen="W01", recent=cases[:4], total=len(cases), q=q, results=results,
                               deleted=deleted_view(q),
                               new_case=request.args.get("new") == "1", case=None)

    @app.get("/cases")
    def w01a():
        if not be.search():  # All cases stays hidden until the first case exists (canvas, 22 Dec 2026)
            return redirect(url_for("w01"))
        q, status, sort = request.args.get("q", ""), request.args.get("status", ""), request.args.get("sort", "updated")
        matched = lists(q)
        counts = {s: sum(1 for c in matched if c["status"] == s) for s in STATUSES}
        awaiting = sum(1 for c in matched if c["awaiting"])
        cases = ([c for c in matched if c["status"] == status] if status in STATUSES else
                 [c for c in matched if c["awaiting"]] if status == "awaiting" else list(matched))
        key, rev = {"updated": ("updated_at", True), "created": ("created_at", True), "id": ("id", False)}.get(sort, ("updated_at", True))
        cases.sort(key=lambda c: c[key] or 0, reverse=rev)
        return render_template("w01a.html", screen="W01a", cases=cases, counts=counts, total=len(matched), awaiting=awaiting,
                               deleted=deleted_view(q),
                               all_total=len(be.search()), q=q, status=status, sort=sort,
                               new_case=request.args.get("new") == "1", case=None)

    @app.get("/cases/<cid>")
    def w02(cid):
        c = get_case(cid)
        screen = "W04" if not c["total"] and not c["inherited"] else ("W02a" if request.args.get("reopen") and c["closed"] else
                                                                     "W02b" if request.args.get("delete") and c["closed"] else "W02")
        return render_template("w02.html", screen=screen, case=c, created=request.args.get("created") == "1",
                               reopen=screen == "W02a", delete=screen == "W02b", show_history=request.args.get("history") == "1", step=None,
                               run=analysis_view(c["id"]) if c["status"] == "Pending Analysis" else None,
                               can_start=not c["closed"] and any(e["status"] == "removed" and not e["inherited"] for e in c["evidence"]))

    @app.get("/cases/<cid>/upload")
    def w05(cid):
        c = get_case(cid)
        if c["closed"]:
            return redirect(url_for("w02", cid=c["id"], reopen=1))
        r = be.running_image()
        busy = None
        if r and r["case_id"] != c["id"]:
            own = [e for e in be.lineage_evidence(r["case_id"]) if e["case_id"] == r["case_id"] and e["queue_status"] != "removed"]
            busy = {"case_id": r["case_id"], "total": len(own),
                    "done": sum(1 for e in own if e["queue_status"] in ("screened", "failed"))}
        back = request.args.get("back") or url_for("w02", cid=c["id"])
        if not back.startswith("/"):
            back = url_for("w02", cid=c["id"])
        rf = request.args.get("requested_for")
        req = None
        if rf:
            target = next((e for e in c["evidence"] if e["id"] == rf), None)
            if target and not target["inherited"]:
                req = {"id": rf, "name": target["name"], "format": target["format"], "size": target["size"],
                       "width": target["width"], "height": target["height"], "image_url": target["image_url"],
                       "needs": (target["request"] or {}).get("needs", []),
                       "at": (target["request"] or {}).get("at") or (target["decision"] or {}).get("at"),
                       "why": (target["decision"] or {}).get("note", "")}
        return render_template("w05.html", screen="W05", case=c, step=1, busy=busy, back=back,
                               allowed="JPEG, PNG or WebP", max_mb=20, requested=req)

    @app.get("/cases/<cid>/analysis")
    def w06(cid):
        c = get_case(cid)
        rv = analysis_view(c["id"])
        screen = "W06" if rv and rv["just_started"] else "W07"
        tpl = "_analysis_panel.html" if request.args.get("partial") else "w06.html"
        return render_template(tpl, screen=screen, case=c, run=rv, step=2)

    @app.get("/cases/<cid>/review")
    def w08(cid):
        c = get_case(cid)
        analysed = [e for e in c["evidence"] if e["status"] in ("screened", "failed")]
        selected = next((e for e in analysed if e["id"] == request.args.get("e")), None)
        if not selected and analysed:   # phase 4: in confirm order, from the first image without a decision
            selected = next((e for e in analysed if not e["decision"]), None) or next(
                (e for e in analysed if e["decision"]["value"] == NEEDS_MORE), analysed[0])
        position = None
        if selected:
            ids = [e["id"] for e in c["evidence"]]
            position = {"index": ids.index(selected["id"]) + 1, "total": len(ids)}
        idx = analysed.index(selected) if selected else 0
        if selected:
            with_exam(selected, c["id"])
        return render_template("w08.html", screen="W08", case=c, analysed=analysed, selected=selected, step=3,
                               position=position, outcomes=list(FINAL_DECISIONS), decisions=list(DECISIONS),
                               finalise=request.args.get("finalise") == "1" and not c["closed"],
                               prev=analysed[idx - 1] if idx > 0 else None,
                               next=analysed[idx + 1] if selected and idx + 1 < len(analysed) else None)

    @app.get("/cases/<cid>/notes")
    def w09(cid):
        c = get_case(cid)
        need = [e for e in c["evidence"] if e["decision"] and e["decision"]["value"] == NEEDS_MORE]
        selected = next((e for e in need if e["id"] == request.args.get("e")), need[0] if need else None)
        newer = [e for e in c["evidence"] if selected and e["requested_for"] == selected["id"]]
        return render_template("w09.html", screen="W09", case=c, need=need, selected=selected, newer=newer,
                               needs=list(REQUEST_ITEMS), step=4, status_note=NEEDS_MORE if selected else None)

    @app.get("/cases/<cid>/report")
    def w10(cid):
        c = get_case(cid)
        return render_template("w10.html", screen="W10", step=5, outcomes=list(FINAL_DECISIONS), **report_view(c))

    @app.get("/cases/<cid>/report/print")
    def report_print(cid):
        c = get_case(cid)
        be.note_report(c["id"], "PDF")          # "report exported" is logged for PDF as well as JSON
        return render_template("report_print.html", **report_view(c))

    @app.get("/settings")
    def settings():
        # W01b (read-only). Every value is read from the running app; nothing is typed in.
        models = [(name, repo, w) for repo, name, w in be.engine.models]
        files = [p for p in be.root.rglob("*") if p.is_file()]
        size = sum(p.stat().st_size for p in files)
        human = next(f"{size / 1024 ** i:.1f} {u}" for i, u in enumerate(["B", "KB", "MB", "GB", "TB"]) if size < 1024 ** (i + 1) or u == "TB")
        evidence = be.conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
        hosted = os.environ.get("HOSTED_ON")    # set on the online server, e.g. "an AWS server in Mumbai"
        device = [("Case data stored in", f"The disk of {hosted}" if hosted else str(be.root.resolve())),
                  ("Database", f"SQLite, one file ({Path(be.db_path).name})"),
                  ("Cases", str(len(be.search()))),
                  ("Evidence images", str(evidence)),
                  ("Storage used", f"{human} in {len(files)} files"),
                  ("Runs at", f"{request.host} ({hosted})" if hosted else f"{request.host} (this machine)"),
                  ("Investigator", f"{ACTOR} (placeholder)")]          # BU-03: one setting, a dummy name for now
        eng = be.engine
        if eng.simulated:
            loaded, status = False, f"Not loaded: the stub engine (v{eng.version}) simulates results until the real models are plugged in."
        elif eng.available():
            loaded, status = True, f"Loaded on this machine by the {eng.name} engine (v{eng.version})."
        else:
            loaded, status = False, f"Not available: the {eng.name} engine (v{eng.version}) could not load them."
        about = [f"Sentinel Vision  ·  local build  ·  screening engine {eng.name} v{eng.version}",
                 ("Analysis runs on the server; images stay on its disk. Use sample images only." if hosted else
                  "Analysis runs in this app on this machine; images stay in the data folder above."),
                 "Screening results support the investigator's judgement; they don't prove manipulation."]
        t = be.self_test_state()            # BU-12: the last self-test, passed or which part failed, and when
        self_test = ("Last self-test: " + ("passed" if t["ok"] else f"failed ({t['failed']})") + "  ·  "
                     + when(t["at"]) + "  (" + ("simulated by the stub engine; no models to test" if t.get("simulated")
                     else "a test image through every model and the face detector") + ")")
        return render_template("settings.html", screen="Settings", models=models, case=None, device=device, about=about,
                               models_loaded=loaded, model_status=status, demo=False, model_states=eng.model_states(),
                               self_test=self_test)

    @app.get("/evidence/<eid>/image")
    def evidence_image(eid):
        try:
            e = be.evidence(eid)
        except KeyError:
            abort(404)
        if Path(e["working_path"]).exists():
            return send_file(e["working_path"], mimetype="image/png", max_age=3600)
        # Not screened yet, so no working copy: show the original (read-only file).
        mime = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}.get(e["format"], "application/octet-stream")
        return send_file(e["original_path"], mimetype=mime, max_age=60)

    @app.get("/evidence/<eid>/plot/<name>")
    def evidence_plot(eid, name):
        png = be.plot(eid, name)
        if png is None:
            abort(404)
        return Response(png, mimetype="image/png")

    @app.get("/evidence/<eid>/difference/<other>")
    def evidence_difference(eid, other):
        try:
            png, _ = be.difference_picture(eid, other)
        except (KeyError, OSError):
            abort(404)
        return Response(png, mimetype="image/png")

    # -------------------------------------------------------------- API

    def fail(exc, code=400):
        return jsonify(error=str(exc)), code

    @app.errorhandler(Invalid)
    def invalid(exc):
        return fail(exc)

    @app.errorhandler(KeyError)
    def missing(exc):
        return fail(f"Not found: {exc}", 404)

    def body():
        return request.get_json(silent=True) or {}

    @app.post("/api/cases")
    def api_create():
        d = body()
        cid = be.create_case(d.get("title"), d.get("description"))
        if (d.get("question") or "").strip():
            be.save_question(cid, d["question"])
        return jsonify(id=cid, url=url_for("w02", cid=cid, created=1))

    @app.get("/api/cases")
    def api_cases():
        return jsonify([{k: c[k] for k in ("id", "title", "status", "label", "total", "updated_at")} for c in lists(request.args.get("q", ""))])

    @app.post("/api/cases/<cid>/reopen")
    def api_reopen(cid):
        d = body()
        target = be.reopen(cid.upper(), d.get("mode"), d.get("statement"), d.get("confirm"))
        return jsonify(url=url_for("w05", cid=target, back=url_for("w02", cid=target)))

    @app.post("/api/cases/<cid>/delete")
    def api_delete(cid):
        """W02b: delete a Closed case with no child case, by hand (BU-15)."""
        d = body()
        n = be.delete_case(cid.upper(), bool(d.get("statement")), d.get("confirm"))
        return jsonify(url=url_for("w01"), deleted=n)

    @app.post("/api/cases/<cid>/staging")
    def api_stage(cid):
        f = request.files.get("file")
        if not f:
            raise Invalid("No file received.")
        return jsonify(be.stage_file(cid.upper(), f.filename, f.read(), request.form.get("session", "")))

    @app.delete("/api/staging/<sid>")
    def api_unstage(sid):
        be.discard_staged(sid)
        return jsonify(ok=True)

    @app.post("/api/cases/<cid>/confirm")
    def api_confirm(cid):
        d = body()
        ids, queued = be.confirm(cid.upper(), d.get("staging_ids", []), d.get("requested_for"))
        return jsonify(evidence_ids=ids, queued=queued, url=url_for("w06", cid=cid.upper()))

    @app.get("/api/status")
    def api_status():
        return jsonify(statusbar())

    @app.post("/api/cases/<cid>/run/<action>")
    def api_run(cid, action):
        cid = cid.upper()
        actions = {"pause": be.pause, "resume": be.resume, "cancel": be.cancel_analysis, "start": be.start_analysis,
                   "keep": be.note_left_running}
        if action not in actions:
            abort(404)
        actions[action](cid)
        return jsonify(ok=True)

    @app.post("/api/evidence/<eid>/decision")
    def api_decision(eid):
        """W08 Save decision: one image, in the case it is shown in. It never closes the case (BU-01)."""
        d = body()
        cid = (d.get("case") or be.evidence(eid)["case_id"]).upper()
        be.decide(eid, d.get("value"), d.get("note", ""), cid)
        if d.get("value") == NEEDS_MORE:
            return jsonify(remaining=len(be.undecided(cid)), url=url_for("w09", cid=cid, e=eid))
        left = be.undecided(cid)
        ready = [e for e in left if e["queue_status"] in ("screened", "failed") and e["id"] != eid]
        nxt = next((e for e in ready if not be.latest_decision(e["id"], cid)), ready[0] if ready else None)
        return jsonify(remaining=len(left), url=url_for("w08", cid=cid, e=nxt["id"] if nxt else eid))

    @app.post("/api/evidence/<eid>/retry")
    def api_retry(eid):
        """Retry a failed image (W07, W08): back to the end of the queue (BU-02)."""
        be.retry(eid)
        return jsonify(url=url_for("w06", cid=be.evidence(eid)["case_id"]))

    @app.post("/api/evidence/<eid>/request")
    def api_request(eid):
        d = body()
        cid = (d.get("case") or be.evidence(eid)["case_id"]).upper()
        be.request_evidence(eid, d.get("needs", []), d.get("other", ""), bool(d.get("awaiting")), cid)
        return jsonify(url=url_for("w02", cid=cid)) if d.get("awaiting") else jsonify(ok=True)

    # The examination (gaps board, 22 Dec)
    @app.post("/api/cases/<cid>/question")
    def api_question(cid):
        be.save_question(cid.upper(), body().get("question"))
        return jsonify(ok=True)

    @app.post("/api/evidence/<eid>/checklist")
    def api_checklist(eid):
        d = body()
        be.save_checklist(eid, d.get("case"), d.get("source"), d.get("answers"))
        return jsonify(ok=True)

    @app.post("/api/evidence/<eid>/review")
    def api_review(eid):
        d = body()
        be.save_review(eid, d.get("case"), d.get("reviewer"), d.get("verdict"), d.get("note"))
        return jsonify(ok=True)

    @app.post("/api/evidence/<eid>/copy")
    def api_copy(eid):
        d = body()
        be.save_copy(eid, d.get("case"), d.get("other"), d.get("answer"), d.get("note"))
        return jsonify(ok=True)

    @app.get("/api/cases/<cid>/report/versions/<int:version>")
    def api_final_report(cid, version):
        text = be.final_report(cid.upper(), version)
        return Response(text, mimetype="application/json",
                        headers={"Content-Disposition": f"attachment; filename={cid.upper()}-final-report-v{version}.json"})

    @app.post("/api/cases/<cid>/notes")
    def api_notes(cid):
        be.save_notes(cid.upper(), body().get("notes", ""))
        return jsonify(ok=True)

    @app.post("/api/cases/<cid>/close")
    def api_close(cid):
        d = body()
        be.close(cid.upper(), d.get("final_decision"), d.get("note", ""))
        return jsonify(url=url_for("w10", cid=cid.upper()))

    @app.get("/api/evidence/<eid>/report")
    def api_image_report(eid):
        rep = be.image_report(eid)
        return Response(json.dumps(rep, indent=2), mimetype="application/json",
                        headers={"Content-Disposition": f"attachment; filename={eid.replace('.', '-')}-report.json"})

    @app.get("/api/cases/<cid>/report")
    def api_report(cid):
        rep = be.report(cid.upper())
        return Response(json.dumps(rep, indent=2), mimetype="application/json",
                        headers={"Content-Disposition": f"attachment; filename={cid.upper()}-report.json"})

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

    return app
