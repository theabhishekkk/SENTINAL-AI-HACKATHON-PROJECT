from contextlib import closing
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from uuid import uuid4
import hmac
import json
import os
import secrets
import sqlite3

from flask import (
    Flask, abort, flash, redirect, render_template, request, send_file, session, url_for,
)
from werkzeug.exceptions import RequestEntityTooLarge

from plugin_screening import PluginEngine, screen_with_plugin
from screening import HIGH, LOW, MAX_BYTES, InvalidImage, ModelEngine, screen

DECISIONS = ("Refer to Lab", "No Further Action", "Need More Info")
VIEWS = {"original": "Original preview", "ela": "ELA view · JPEG Q90",
         "noise": "Blur residual", "fft": "Frequency spectrum"}
ENGINES = {"ensemble": "Proposal ensemble", "plugin": "Sentinel AI plugin"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id TEXT PRIMARY KEY,
    analysis TEXT NOT NULL,
    original BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS previews (
    scan_id TEXT NOT NULL REFERENCES scans(id),
    name TEXT NOT NULL,
    png BLOB NOT NULL,
    PRIMARY KEY (scan_id, name)
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY,
    scan_id TEXT NOT NULL REFERENCES scans(id),
    record TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS reviews_by_scan ON reviews (scan_id, id);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_app(directory=None, engine=None, plugin_engine=None):
    app = Flask(__name__)
    app.secret_key = secrets.token_bytes(32)
    app.config.update(
        MAX_CONTENT_LENGTH=MAX_BYTES + 128 * 1024,
        # This must exceed the 64 KB parser chunk, or larger uploads fail with a 413.
        MAX_FORM_MEMORY_SIZE=500_000,
        SESSION_COOKIE_SAMESITE="Strict",
        TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
    )
    root = Path(directory or os.environ.get("SENTINEL_DATA_DIR", Path(__file__).parent / ".evidence"))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    database = root / "scans.sqlite3"
    model_engine = engine if engine is not None else ModelEngine()
    plugin_engine = plugin_engine if plugin_engine is not None else PluginEngine()
    low = float(os.environ.get("SENTINEL_LOW_CUTOFF", LOW))
    high = float(os.environ.get("SENTINEL_HIGH_CUTOFF", HIGH))
    if not 0 < low < 0.5 < high < 1:
        raise ValueError("Screening cutoffs must satisfy 0 < low < 0.5 < high < 1.")

    def connect():
        connection = sqlite3.connect(database)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    with closing(connect()) as db, db:
        db.executescript(SCHEMA)

    @app.before_request
    def verify_form():
        if request.method == "POST":
            token = session.get("form_token")
            supplied = request.form.get("form_token", "")
            if not token or not hmac.compare_digest(token.encode(), supplied.encode()):
                abort(400, "Reload the workbench before submitting this form.")

    @app.context_processor
    def forms():
        if "form_token" not in session:
            session["form_token"] = secrets.token_urlsafe(32)
        return {"form_token": session["form_token"]}

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'"
        )
        return response

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_):
        return show_intake("Choose an image up to 20 MB."), 413

    def show_intake(error=None):
        with closing(connect()) as db:
            scans = db.execute(
                "SELECT id, analysis, EXISTS(SELECT 1 FROM reviews WHERE scan_id = scans.id) AS reviewed "
                "FROM scans ORDER BY rowid DESC LIMIT 12"
            ).fetchall()
        recent = [
            {"id": scan["id"], "analysis": json.loads(scan["analysis"]), "reviewed": scan["reviewed"]}
            for scan in scans
        ]
        return render_template("intake.html", recent=recent, error=error, engines=ENGINES)

    def get_report(scan_id):
        with closing(connect()) as db:
            scan = db.execute("SELECT analysis FROM scans WHERE id = ?", (scan_id,)).fetchone()
            if scan is None:
                abort(404)
            reviews = db.execute("SELECT record FROM reviews WHERE scan_id = ? ORDER BY id", (scan_id,))
            history = [json.loads(row["record"]) for row in reviews]
        return {"schema_version": 1, **json.loads(scan["analysis"]),
                "review": history[-1] if history else None, "review_history": history}

    @app.get("/")
    def intake():
        return show_intake()

    @app.post("/scan")
    def scan():
        received = now()
        upload = request.files.get("image")
        if upload is None or not upload.filename:
            return show_intake("Choose a still image to start screening."), 400
        engine_name = request.form.get("engine", "ensemble")
        if engine_name not in ENGINES:
            return show_intake("Choose one of the listed screening engines."), 400
        filename = upload.filename.replace("\\", "/").rsplit("/", 1)[-1]
        filename = "".join(char for char in filename if char.isprintable())[:255] or "image"
        raw = upload.stream.read(MAX_BYTES + 1)
        try:
            if engine_name == "plugin":
                analysis, previews = screen_with_plugin(raw, plugin_engine)
            else:
                analysis, previews = screen(raw, model_engine, low, high)
        except InvalidImage as error:
            return show_intake(str(error)), 400
        scan_id = f"EV-{uuid4().hex}"
        analysis.update(evidence_id=scan_id, filename=filename, received_at=received,
                        engine=ENGINES[engine_name])
        with closing(connect()) as db, db:
            db.execute("INSERT INTO scans (id, analysis, original) VALUES (?, ?, ?)",
                       (scan_id, json.dumps(analysis, allow_nan=False), raw))
            db.executemany("INSERT INTO previews (scan_id, name, png) VALUES (?, ?, ?)",
                           [(scan_id, name, png) for name, png in previews.items()])
        return redirect(url_for("review", scan_id=scan_id), code=303)

    @app.get("/scans/<scan_id>")
    def review(scan_id):
        report = get_report(scan_id)
        return render_template("review.html", report=report, views=VIEWS, decisions=DECISIONS)

    @app.post("/scans/<scan_id>/decision")
    def save_decision(scan_id):
        report = get_report(scan_id)
        decision = request.form.get("decision", "")
        notes = request.form.get("notes", "").strip()
        if decision not in DECISIONS or not notes or len(notes) > 2000:
            return render_template(
                "review.html", report=report, views=VIEWS, decisions=DECISIONS,
                form_decision=decision, form_notes=notes[:2000],
                error="Choose a decision and enter a rationale of up to 2,000 characters.",
            ), 400
        saved_at = now()
        received_at = datetime.fromisoformat(report["received_at"])
        review_seconds = (datetime.fromisoformat(saved_at) - received_at).total_seconds()
        record = {"decision": decision, "notes": notes, "saved_at": saved_at,
                  "seconds_since_intake": max(0, review_seconds)}
        with closing(connect()) as db, db:
            db.execute("INSERT INTO reviews (scan_id, record) VALUES (?, ?)", (scan_id, json.dumps(record)))
        flash("Reviewer decision saved.", "success")
        return redirect(url_for("review", scan_id=scan_id, _anchor="analyst-review"), code=303)

    @app.get("/scans/<scan_id>/preview/<name>")
    def preview(scan_id, name):
        with closing(connect()) as db:
            image = db.execute("SELECT png FROM previews WHERE scan_id = ? AND name = ?",
                               (scan_id, name)).fetchone()
        if image is None:
            abort(404)
        return send_file(BytesIO(image["png"]), mimetype="image/png")

    @app.get("/scans/<scan_id>/original")
    def original(scan_id):
        report = get_report(scan_id)
        with closing(connect()) as db:
            image = db.execute("SELECT original FROM scans WHERE id = ?", (scan_id,)).fetchone()
        return send_file(BytesIO(image["original"]), mimetype="application/octet-stream",
                         as_attachment=True, download_name=report["filename"])

    @app.get("/scans/<scan_id>/report")
    def export_report(scan_id):
        payload = json.dumps(get_report(scan_id), indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        return send_file(BytesIO(payload.encode("utf-8")), mimetype="application/json",
                         as_attachment=True, download_name=f"{scan_id}.json")

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.environ.get("SENTINEL_PORT", "8765")))
