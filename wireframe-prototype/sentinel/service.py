"""Sentinel Vision backend: the Backend Workflow board's stages P0 to P7 as one service.

P0 Case creation · P1 Intake & validation · P2 Evidence registration · P3/P4 Screening (abstract,
see screening.py) with the one-image-at-a-time queue (P4-C4) · P5 Outcome · P6 Decision & record ·
P7 Reports. Every action is written to the case history.
"""
import errno
import hashlib
import io
import json
import os
import re
import shutil
import threading
import time
import uuid
import warnings
from pathlib import Path

from PIL import Image, ImageOps

from . import db
from .exam import NEEDS_OUTSIDE, ExamMixin
from .screening import STAGES, ScreeningRejected, ScreeningUnavailable, StubEngine
from .terminal import show, show_screening

FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
MAX_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 64_000_000
WORKING_SIDE = 1400
EXIF_FIELDS = {271: "Camera make", 272: "Camera model", 305: "Software", 306: "Image modification time",
               36867: "Capture time", 36868: "Digitized time"}      # GPS and serial numbers left out
DECISIONS = ("Refer for examination", "No Further Action", "Additional evidence requested")
FINAL_DECISIONS = ("No Further Action", "Refer for examination")
REQUEST_ITEMS = ("Original file from the source", "Higher-resolution copy", "Uncompressed export")
ACTIVE = ("queued", "screening", "paused")
# BU-03 (decided 22 Dec): who is recorded on every history entry, decision, evidence request, reopen and final
# decision. One setting; a dummy name for now. How a real person is identified (sign-in or a name prompt) is open.
ACTOR = os.environ.get("SENTINEL_INVESTIGATOR", "Demo Investigator")
NOT_REVIEWED = "Not reviewed before referral"          # undecided images in a referred case (BU-01, BU-13)


def ev_label(eid):
    """Evidence IDs are numbered per case (BE-11): the stored key is "CASE-001.EV-001", shown as EV-001."""
    return eid.split(".", 1)[-1]


def ev_full(eid, case_id):
    """Always shown with its Case ID (BE-11): "CASE-001 / EV-001"."""
    return f"{case_id} / {ev_label(eid)}"
REOPEN_STATEMENT = ("I confirm I am reopening {cid} on purpose and understand this is recorded in its case "
                    "history with my name and the time.")


def remove_file(path):
    """Delete a file if it is there. Windows refuses to delete read-only files such as stored originals."""
    path = Path(path)
    if path.exists():
        os.chmod(path, 0o644)
        path.unlink()


class Invalid(ValueError):
    """A request the rules do not allow; the message is shown to the investigator."""


class Cancelled(BaseException):
    """Cancel analysis was asked while an image is being screened (BU-16). Raised from progress(), so the engine stops
    at its next stage. A BaseException, so an engine's own "except Exception" can't swallow it."""


class Backend(ExamMixin):
    Invalid, actor = Invalid, ACTOR
    label, full_label = staticmethod(ev_label), staticmethod(ev_full)

    def __init__(self, data_dir, engine=None):
        self._exam_lock = threading.Lock()
        self.root = Path(data_dir)
        for sub in ("evidence", "working", "staging"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        self.db_path = str(self.root / "sentinel.sqlite3")
        db.init(self.db_path)
        self.engine = engine or StubEngine()
        self._local = threading.local()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._worker = None
        self._waiting = False          # BU-12: images are queued but the screening models aren't available
        self._ready_at = (None, 0.0)   # last readiness answer and when it was asked
        self._need_test = True         # BU-12: the self-test runs at app start and before each analysis starts
        self._self_test = None
        self._stage_note = (None, "")  # e.g. "2 of 3 models done", for the image being screened
        self.requeue_after_restart()
        self.clean_staging()
        self.clean_closed_working_copies()
        self.remove_orphan_originals()
        self.run_self_test()                      # BU-12: at app start

    @property
    def conn(self):
        if not getattr(self._local, "conn", None):
            self._local.conn = db.connect(self.db_path)
        return self._local.conn

    # ------------------------------------------------------------------ history

    def log(self, conn, case_id, action, detail, evidence_id=None, at=None):
        cur = conn.execute("INSERT INTO history (case_id, at, actor, action, evidence_id, detail) VALUES (?,?,?,?,?,?)",
                           (case_id, at or db.utcnow(), ACTOR, action, evidence_id, detail))
        return cur.lastrowid

    # ------------------------------------------------------------------ P0 Case creation

    def create_case(self, title, description="", parent_id=None):
        title, description = (title or "").strip(), (description or "").strip()
        if not title:
            raise Invalid("Enter a case title.")
        with db.Tx(self.conn) as c:
            n = db.next_number(c, "case")
            cid = f"CASE-{n:03d}"
            now = db.utcnow()
            c.execute("INSERT INTO cases (id, seq, title, description, parent_id, created_at) VALUES (?,?,?,?,?,?)",
                      (cid, n, title[:120], description[:1000], parent_id, now))
            self.log(c, cid, "case_created", f"Child case created from {parent_id}" if parent_id else "Case created", at=now)
        return cid

    def case(self, cid):
        row = self.conn.execute("SELECT * FROM cases WHERE id = ?", (cid.upper(),)).fetchone()
        if not row:
            raise KeyError(cid)
        return row

    def children(self, cid):
        return [r["id"] for r in self.conn.execute("SELECT id FROM cases WHERE parent_id = ? AND deleted_at IS NULL "
                                                   "ORDER BY seq", (cid,))]

    def lineage_evidence(self, cid):
        """This case's evidence, plus what a child inherits from its parent (Q4)."""
        row = self.case(cid)
        inherited = self.lineage_evidence(row["parent_id"]) if row["parent_id"] else []
        own = self.conn.execute("SELECT * FROM evidence WHERE case_id = ? ORDER BY seq", (cid,)).fetchall()
        return inherited + list(own)

    def status(self, cid):
        """P0-C2: checked in order Closed, New, Pending Analysis, Pending Review."""
        row = self.case(cid)
        if row["closed"]:
            return "Closed"
        # Counts come only from this case's own evidence, never another case (P0-C2); a new child case is New (P0-F).
        states = [r["queue_status"] for r in self.conn.execute("SELECT queue_status FROM evidence WHERE case_id = ?", (cid,))]
        started = any(s in ("screening", "screened", "failed", "queued", "paused") for s in states)
        if not started:
            return "New"
        if any(s in ACTIVE for s in states) or ("removed" in states and any(s in ("screened", "failed") for s in states)):
            return "Pending Analysis"
        return "Pending Review"

    @staticmethod
    def id_match(cid, q):
        digits, letters = re.sub(r"\D", "", q), re.sub(r"[^a-z]", "", q.lower())
        return bool(digits) and letters in ("", "c", "ca", "cas", "case") and int(digits) == int(cid.split("-")[1])

    def search(self, q=""):
        """Q18: title (any part, any capitals) or a loose Case ID; a parent's ID also finds its children."""
        rows = self.conn.execute("SELECT * FROM cases WHERE deleted_at IS NULL").fetchall()   # BU-15: gone from lists
        q = (q or "").strip()
        if not q:
            return rows
        return [r for r in rows if q.lower() in r["title"].lower() or self.id_match(r["id"], q)
                or (r["parent_id"] and self.id_match(r["parent_id"], q))]

    def deleted_matches(self, q):
        """BU-15: searching a deleted case's ID says when and by whom it was deleted."""
        q = (q or "").strip()
        if not q:
            return []
        return [r for r in self.conn.execute("SELECT * FROM cases WHERE deleted_at IS NOT NULL ORDER BY seq")
                if self.id_match(r["id"], q)]

    def delete_case(self, cid, statement, confirm):
        """BU-15 (decided 22 Dec): nothing is deleted automatically. A Closed case with no child case can be deleted
        by hand on W02b: its images, results, decisions, requests, graph and files go, in one step. The case row
        stays, marked Deleted, and its history stays, with a last entry listing each Evidence ID and SHA-256."""
        row = self.case(cid)
        cid = row["id"]
        if row["deleted_at"]:
            raise Invalid(f"{cid} was already deleted.")
        if not row["closed"]:
            raise Invalid("Only a Closed case can be deleted. Record its final decision first.")
        kids = self.children(cid)
        if kids:
            raise Invalid(f"Not available while the case has a child case ({', '.join(kids)}): its child links to these images.")
        if not statement:
            raise Invalid("Tick the statement to confirm.")
        if (confirm or "") != cid:
            raise Invalid(f"Type {cid} exactly to confirm.")
        images = self.conn.execute("SELECT id, sha256, original_path, working_path FROM evidence WHERE case_id = ? "
                                   "ORDER BY seq", (cid,)).fetchall()
        staged = self.conn.execute("SELECT path FROM staging WHERE case_id = ?", (cid,)).fetchall()
        own = "SELECT id FROM evidence WHERE case_id = ?"
        with db.Tx(self.conn) as c:
            now = db.utcnow()
            c.execute("DELETE FROM edges WHERE case_id = ?", (cid,))
            c.execute("DELETE FROM nodes WHERE case_id = ?", (cid,))
            for table in ("plots", "observations", "outcomes", "file_checks"):
                c.execute(f"DELETE FROM {table} WHERE evidence_id IN ({own})", (cid,))
            for table in ("decisions", "evidence_requests"):        # incl. a child's own decisions on inherited images
                c.execute(f"DELETE FROM {table} WHERE case_id = ? OR evidence_id IN ({own})", (cid, cid))
            # incl. a copy pair (evidence_id "a:b") and a child's own records on inherited images
            c.execute(f"DELETE FROM exam_records WHERE case_id = ? OR evidence_id IN ({own})", (cid, cid))
            c.execute("DELETE FROM final_reports WHERE case_id = ?", (cid,))
            c.execute("DELETE FROM staging WHERE case_id = ?", (cid,))
            c.execute("DELETE FROM evidence WHERE case_id = ?", (cid,))
            c.execute("UPDATE cases SET deleted_at = ?, deleted_by = ?, awaiting = 0 WHERE id = ?", (now, ACTOR, cid))
            listed = "; ".join(f"{ev_label(e['id'])} SHA-256 {e['sha256']}" for e in images) or "no images"
            self.log(c, cid, "case_deleted", f"Case deleted for good: {len(images)} image{'s' * (len(images) != 1)} "
                     f"and their results, decisions, requests and files ({listed})", at=now)
        for e in images:                                          # files go after the records
            remove_file(e["original_path"])
            Path(e["working_path"]).unlink(missing_ok=True)
        for s in staged:
            Path(s["path"]).unlink(missing_ok=True)
        shutil.rmtree(self.root / "evidence" / cid, ignore_errors=True)
        return len(images)

    def last_updated(self, cid):
        return self.conn.execute("SELECT max(at) FROM history WHERE case_id = ?", (cid,)).fetchone()[0]

    def reopen(self, cid, mode, statement, confirm):
        row = self.case(cid)
        if row["deleted_at"]:
            raise Invalid(f"{row['id']} was deleted.")
        if not row["closed"]:
            raise Invalid("This case is not closed.")
        if mode not in ("continue", "child") or not statement or (confirm or "").strip() != row["id"]:
            raise Invalid("Choose an option, tick the statement and type the Case ID exactly.")
        # P0-F: log who, when, the typed Case ID and the statement.
        signed = f'Typed "{confirm.strip()}"; statement accepted: "{REOPEN_STATEMENT.format(cid=cid)}"'
        if mode == "continue":
            with db.Tx(self.conn) as c:
                c.execute("UPDATE cases SET closed = 0, final_decision = NULL, decided_at = NULL WHERE id = ?", (cid,))
                self.log(c, cid, "case_reopened", f"Case reopened to continue in this case. {signed}")
            return cid
        child = self.create_case(row["title"], row["description"], parent_id=cid)
        with db.Tx(self.conn) as c:
            self.log(c, cid, "child_case_created", f"Child case {child} started; this case stays Closed. {signed}")
            self.log(c, child, "reopen_signed", f"Started from Closed case {cid}. {signed}")
        return child

    # ------------------------------------------------------------------ P1 Intake & validation

    def _read_image(self, raw):
        """File validation (P1-B): format, size, dimensions, readability, single still frame."""
        if not raw:
            raise Invalid("Damaged or not an image")
        if len(raw) > MAX_BYTES:
            raise Invalid("Larger than 20 MB")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                img = Image.open(io.BytesIO(raw))
                fmt = img.format
                if fmt not in FORMATS:
                    raise Invalid("Not supported")
                if img.width * img.height > MAX_PIXELS:
                    raise Invalid("Larger than 64 megapixels")
                if getattr(img, "n_frames", 1) > 1:
                    raise Invalid("Not a single still image")
                img.load()
                return img, fmt
        except Invalid:
            raise
        except Exception:
            raise Invalid("Damaged or not an image")

    def clean_staging(self, older_than_hours=12):
        """Files added on an Upload page that was left without confirm or discard are never registered."""
        cutoff = time.time() - older_than_hours * 3600
        for row in self.conn.execute("SELECT id, created_at FROM staging").fetchall():
            if db.to_epoch(row["created_at"]) < cutoff:
                self.discard_staged(row["id"])

    def remove_working_copies(self, cid):
        """BE-12 (decided 22 Dec): when a case closes, its images' working copies go; the originals stay, so the
        screens show the originals, and a new screening makes a new copy. Returns how many were removed."""
        n = 0
        for row in self.conn.execute("SELECT working_path FROM evidence WHERE case_id = ? AND queue_status != 'screening'",
                                     (cid,)).fetchall():
            p = Path(row["working_path"])
            if p.exists():
                p.unlink()
                n += 1
        return n

    def remove_orphan_originals(self):
        """BU-06: at app start, original files with no record (left by an older failed confirm) are removed."""
        known = {r["original_path"] for r in self.conn.execute("SELECT original_path FROM evidence")}
        for f in (self.root / "evidence").rglob("*"):
            if f.is_file() and str(f) not in known:
                remove_file(f)

    def clean_closed_working_copies(self):
        """BE-12: at app start, remove any working copies left from Closed cases."""
        for row in self.conn.execute("SELECT id FROM cases WHERE closed = 1").fetchall():
            self.remove_working_copies(row["id"])

    MIN_FREE_BYTES = 1024 ** 3      # keep 1 GB free on the server's disk

    def stage_file(self, cid, filename, raw, session=""):
        """Hold an added file in the isolated staging area and check it. Nothing is registered yet."""
        if self.case(cid)["closed"]:
            raise Invalid("Reopen the case before adding evidence.")
        if shutil.disk_usage(self.root).free - len(raw) < self.MIN_FREE_BYTES:
            raise Invalid("The server is low on space, so new evidence can't be stored right now.")
        sha = hashlib.sha256(raw).hexdigest()
        problem, fmt, width, height = None, None, None, None
        try:
            img, fmt = self._read_image(raw)
            width, height = img.size
        except Invalid as exc:
            problem = str(exc)
        if not problem:
            dup = next((ev_full(e["id"], e["case_id"]) for e in self.lineage_evidence(cid) if e["sha256"] == sha), None)
            if dup:
                problem = f"Already in this case as {dup}"
            else:
                twin = self.conn.execute("SELECT original_name FROM staging WHERE case_id = ? AND session = ? AND sha256 = ? AND ok = 1",
                                         (cid, session, sha)).fetchone()
                if twin:
                    problem = f"Same file as {twin['original_name']}"
        sid = uuid.uuid4().hex
        path = self.root / "staging" / sid
        path.write_bytes(raw)
        with db.Tx(self.conn) as c:
            c.execute("INSERT INTO staging (id, case_id, session, original_name, path, sha256, size_bytes, format, width, height, ok, problem, created_at)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (sid, cid, (session or "")[:64], (filename or "image")[:200], str(path), sha, len(raw), fmt, width, height,
                       int(problem is None), problem, db.utcnow()))
        return {"staging_id": sid, "ok": problem is None, "problem": problem,
                "format": fmt or "Unknown", "width": width, "height": height, "size": len(raw)}

    def discard_staged(self, sid):
        row = self.conn.execute("SELECT * FROM staging WHERE id = ?", (sid,)).fetchone()
        if row:
            Path(row["path"]).unlink(missing_ok=True)
            self.conn.execute("DELETE FROM staging WHERE id = ?", (sid,))

    # ------------------------------------------------------------------ P2 Evidence registration

    @staticmethod
    def _exif(img):
        meta = img.getexif()
        nested = meta.get_ifd(34665)
        exif = {}
        for tag, label in EXIF_FIELDS.items():
            value = nested.get(tag, meta.get(tag))
            if value not in (None, ""):
                exif[label] = str(value).strip()[:120]
        flags = []
        if not exif:
            flags.append("No EXIF data (common after messaging apps)")
        if exif.get("Software"):
            flags.append(f"Software tag: {exif['Software']}")
        if exif.get("Capture time") and exif.get("Image modification time") \
                and exif["Capture time"] != exif["Image modification time"]:
            flags.append("Modification time differs from capture time")
        return exif, flags

    def confirm(self, cid, staging_ids, requested_for=None):
        """The one confirm in W05 (Q7, Q13): Evidence IDs, SHA-256, EXIF and working copies, then queue."""
        row = self.case(cid)
        if row["closed"]:
            raise Invalid("Reopen the case before adding evidence.")
        staged = [self.conn.execute("SELECT * FROM staging WHERE id = ? AND case_id = ?", (s, cid)).fetchone()
                  for s in staging_ids]
        if not staged or any(s is None for s in staged):
            raise Invalid("Add at least one image.")
        if any(not s["ok"] for s in staged):
            raise Invalid("Remove or replace the file with a problem first.")
        if requested_for and not self.conn.execute("SELECT 1 FROM evidence WHERE id = ? AND case_id = ?",
                                                   (requested_for, cid)).fetchone():
            requested_for = None                                  # same case only, never across cases (P2-C)
        busy = self.running_image()
        ids, written = [], []
        if shutil.disk_usage(self.root).free - sum(s["size_bytes"] for s in staged) < self.MIN_FREE_BYTES:
            raise Invalid("Nothing was saved: the images could not be stored (not enough disk space). "
                          "They are still here: try Confirm again.")
        try:
            with db.Tx(self.conn) as c:
                now = db.utcnow()
                rank = (c.execute("SELECT max(queue_rank) FROM evidence").fetchone()[0] or 0) + 1
                paused = c.execute("SELECT 1 FROM evidence WHERE case_id = ? AND queue_status = 'paused'", (cid,)).fetchone()
                for s in staged:
                    raw = Path(s["path"]).read_bytes()
                    if hashlib.sha256(raw).hexdigest() != s["sha256"]:
                        raise Invalid("A file changed after it was checked. Add it again.")
                    img, fmt = self._read_image(raw)
                    exif, flags = self._exif(img)
                    n = db.next_number(c, "evidence")                 # global order only
                    number = c.execute("SELECT count(*) FROM evidence WHERE case_id = ?", (cid,)).fetchone()[0] + 1
                    eid = f"{cid}.EV-{number:03d}"                     # numbered per case (BE-11)
                    case_dir = self.root / "evidence" / cid
                    case_dir.mkdir(exist_ok=True)
                    original = case_dir / f"{ev_label(eid)}.{FORMATS[fmt]}"
                    remove_file(original)                              # a file with no record (BU-06)
                    written.append(original)
                    original.write_bytes(raw)
                    os.chmod(original, 0o444)                         # the original stays untouched
                    working_path = self.root / "working" / f"{eid}.png"   # made when the image is screened (What is stored)
                    c.execute("""INSERT INTO evidence (id, seq, case_id, requested_for, original_name, format, size_bytes, width,
                                 height, sha256, exif_json, flags_json, original_path, working_path, added_at, queue_status,
                                 queue_rank) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                              (eid, n, cid, requested_for, s["original_name"], fmt, s["size_bytes"], img.width, img.height,
                               s["sha256"], json.dumps(exif), json.dumps(flags), str(original), str(working_path), now,
                               "queued", rank))           # BE-07: queued even in a paused case; only paused images wait
                    rank += 1
                    c.execute("INSERT INTO nodes (case_id, kind, evidence_id, attrs_json, created_at) VALUES (?, 'image', ?, ?, ?)",
                              (cid, eid, json.dumps({"sha256": s["sha256"]}), now))
                    ids.append(eid)
                    c.execute("DELETE FROM staging WHERE id = ?", (s["id"],))   # its file goes after the commit
                label = f"{ev_label(ids[0])} to {ev_label(ids[-1])}" if len(ids) > 1 else ev_label(ids[0])
                self.log(c, cid, "evidence_added", f"{len(ids)} image{'s' * (len(ids) != 1)} confirmed ({label})"
                         + (f" for {ev_label(requested_for)}" if requested_for else ""), at=now)
                self.log(c, cid, "analysis_queued", f"Analysis queued for {label}" + (
                    f", behind {busy['case_id']}" if busy else "") + (
                    "; the images paused earlier still wait for Resume" if paused else ""), at=now)
                c.execute("UPDATE cases SET awaiting = 0 WHERE id = ?", (cid,))
        except Exception as exc:
            # BU-06 (decided 22 Dec): nothing from a failed confirm is kept (no records, no original files); the
            # files stay in the upload area and W05 says why, so the investigator can Confirm again.
            for f in written:
                remove_file(f)
            if isinstance(exc, Invalid):
                raise Invalid(f"Nothing was saved: {exc}") from exc
            why = ("not enough disk space" if getattr(exc, "errno", None) == errno.ENOSPC else
                   (exc.strerror or type(exc).__name__).lower() if isinstance(exc, OSError) else type(exc).__name__)
            raise Invalid(f"Nothing was saved: the images could not be stored ({why.rstrip('.')}). "
                          "They are still here: try Confirm again.") from exc
        for s in staged:
            Path(s["path"]).unlink(missing_ok=True)
        self.analysis_starting()
        return ids, bool(busy)

    def requeue_after_restart(self):
        """BE-02 (decided 22 Dec): images left "screening" go back to the queue, first in line. Nothing half-saved
        is kept, the restart doesn't use up the image's one retry, and the case history records it."""
        with db.Tx(self.conn) as c:
            stuck = c.execute("SELECT id, case_id, working_path, cancel_requested FROM evidence "
                              "WHERE queue_status = 'screening' ORDER BY queue_rank").fetchall()
            for r in stuck:
                if r["cancel_requested"]:                 # BU-16: a cancel asked before the stop still counts
                    self._save_cancelled(c, r["id"], r["case_id"])
            rows = [r for r in stuck if not r["cancel_requested"]]
            first = c.execute("SELECT min(queue_rank) FROM evidence WHERE queue_status = 'queued'").fetchone()[0]
            start = (first if first is not None else 1) - len(rows) - 1
            for i, r in enumerate(rows):
                c.execute("UPDATE evidence SET queue_status = 'queued', stage = NULL, started_at = NULL, "
                          "attempts = MAX(attempts - 1, 0), queue_rank = ? WHERE id = ?", (start + i, r["id"]))
                self.log(c, r["case_id"], "analysis_requeued", f"Analysis of {ev_label(r['id'])} was interrupted by a "
                         "restart; it is back in the queue, first in line", r["id"])
        for r in stuck:                               # a working copy may be half-written: make it again
            Path(r["working_path"]).unlink(missing_ok=True)

    @staticmethod
    def make_working_copy(raw, path):
        """Orientation fixed, RGB, longest side at most 1,400 px. The original is never touched. Written to a
        temporary file and moved into place, so a stop mid-write never leaves a half-written copy."""
        if Path(path).exists():
            return
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw)))
        if img.has_transparency_data:                 # on white, as the screening plugin does
            rgba = img.convert("RGBA")
            img = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
        img = img.convert("RGB")
        img.thumbnail((WORKING_SIDE, WORKING_SIDE))
        tmp = f"{path}.part"
        img.save(tmp, "PNG")
        os.replace(tmp, path)

    def note_report(self, cid, kind):
        """Log "report exported" for downloads built outside report() (the PDF print view)."""
        with db.Tx(self.conn) as c:
            self.log(c, cid, "report_exported", f"Report exported ({kind})")

    def original_bytes(self, eid):
        e = self.evidence(eid)
        return Path(e["original_path"]).read_bytes(), e["format"]

    def evidence(self, eid):
        row = self.conn.execute("SELECT * FROM evidence WHERE id = ?", (eid,)).fetchone()
        if not row:
            raise KeyError(eid)
        return row

    # ------------------------------------------------------------------ P4-C4 queue: one image at a time

    def running_image(self):
        return self.conn.execute("SELECT * FROM evidence WHERE queue_status = 'screening'").fetchone()

    def waiting_count(self):
        return self.conn.execute("SELECT count(*) FROM evidence WHERE queue_status = 'queued'").fetchone()[0]

    def pause(self, cid):
        """Pause after this image: the image being screened finishes; the case's other images wait."""
        with db.Tx(self.conn) as c:
            n = c.execute("UPDATE evidence SET queue_status = 'paused' WHERE case_id = ? AND queue_status = 'queued'",
                          (cid,)).rowcount
            current = c.execute("SELECT id FROM evidence WHERE case_id = ? AND queue_status = 'screening'", (cid,)).fetchone()
            if not n and not current:
                raise Invalid("Nothing is waiting to be paused.")
            self.log(c, cid, "analysis_paused", "Pause requested: stops after the current image"
                     if current else "Analysis paused")

    def resume(self, cid):
        """Resume puts the case's waiting images next in line."""
        with db.Tx(self.conn) as c:
            first = c.execute("SELECT min(queue_rank) FROM evidence WHERE queue_status = 'queued'").fetchone()[0]
            rows = c.execute("SELECT id FROM evidence WHERE case_id = ? AND queue_status = 'paused' ORDER BY queue_rank",
                             (cid,)).fetchall()
            if not rows:
                raise Invalid("Nothing is paused.")
            start = (first if first is not None else 1) - len(rows) - 1
            for i, r in enumerate(rows):
                c.execute("UPDATE evidence SET queue_status = 'queued', queue_rank = ? WHERE id = ?", (start + i, r["id"]))
            self.log(c, cid, "analysis_resumed", "Analysis resumed: next in line")
        self.analysis_starting()

    def cancel_analysis(self, cid):
        """BU-16: the case's waiting and paused images become Not analysed at once. An image being screened stops at
        its next stage: nothing from it is saved, its try doesn't count, and it becomes Not analysed too. Saved
        results stay, and the next case in the queue starts. Start analysis puts the images back."""
        with db.Tx(self.conn) as c:
            n = c.execute("UPDATE evidence SET queue_status = 'removed' WHERE case_id = ? AND queue_status IN ('queued', 'paused')",
                          (cid,)).rowcount
            current = c.execute("SELECT id FROM evidence WHERE case_id = ? AND queue_status = 'screening' "
                                "AND cancel_requested = 0", (cid,)).fetchone()
            if not n and not current:
                raise Invalid("Nothing is waiting or being analysed.")
            if current:
                c.execute("UPDATE evidence SET cancel_requested = 1 WHERE id = ?", (current["id"],))
            parts = [f"{n} waiting image{'s' * (n != 1)} not analysed"] if n else []
            parts += [f"{ev_label(current['id'])} stops at its next stage"] if current else []
            self.log(c, cid, "analysis_cancelled", "Analysis cancelled: " + "; ".join(parts) + ". Evidence and Evidence IDs kept")

    def _cancel_asked(self, eid):
        return bool(self.conn.execute("SELECT cancel_requested FROM evidence WHERE id = ?", (eid,)).fetchone()[0])

    def _save_cancelled(self, c, eid, cid):
        c.execute("UPDATE evidence SET queue_status = 'removed', stage = NULL, started_at = NULL, cancel_requested = 0, "
                  "attempts = MAX(attempts - 1, 0) WHERE id = ?", (eid,))
        self.log(c, cid, "screening_cancelled", f"Screening of {ev_label(eid)} stopped: not analysed, nothing saved", eid)

    def _stop_cancelled(self, eid, cid):
        Path(self.evidence(eid)["working_path"]).unlink(missing_ok=True)
        with db.Tx(self.conn) as c:
            self._save_cancelled(c, eid, cid)
        return True

    def stage_note(self, eid):
        """How far the running stage is ("2 of 3 models done"), or an empty string."""
        return self._stage_note[1] if self._stage_note[0] == eid else ""

    def start_analysis(self, cid):
        """Put the images left Not analysed by Cancel analysis back at the end of the queue."""
        if self.case(cid)["closed"]:
            raise Invalid("The case is closed. Reopen it first.")
        with db.Tx(self.conn) as c:
            rank = (c.execute("SELECT max(queue_rank) FROM evidence").fetchone()[0] or 0) + 1
            rows = c.execute("SELECT id FROM evidence WHERE case_id = ? AND queue_status = 'removed' ORDER BY seq", (cid,)).fetchall()
            if not rows:
                raise Invalid("No images are waiting to be analysed.")
            for i, r in enumerate(rows):
                c.execute("UPDATE evidence SET queue_status = 'queued', queue_rank = ? WHERE id = ?", (rank + i, r["id"]))
            self.log(c, cid, "analysis_queued", f"Analysis queued again for {len(rows)} image{'s' * (len(rows) != 1)}")
        self.analysis_starting()

    def note_left_running(self, cid):
        with db.Tx(self.conn) as c:
            self.log(c, cid, "left_running", "Left the case; analysis kept running in the background")

    def start_worker(self):
        if not self._worker:
            self._worker = threading.Thread(target=self._work, name="sentinel-screening", daemon=True)
            self._worker.start()

    def stop_worker(self):
        self._stop.set()
        self._wake.set()

    READY_CHECK_SECONDS = 30

    def models_ready(self, max_age=None):
        """2b readiness check (BU-12): are the screening models loaded and answering? Asked before each image;
        screens reuse an answer up to 30 s old."""
        ok, at = self._ready_at
        if max_age is not None and ok is not None and time.time() - at < max_age:
            return ok
        try:
            ok = bool(self.engine.available())
        except Exception:
            ok = False
        self._ready_at = (ok, time.time())
        return ok

    def run_self_test(self):
        """BU-12: the engine runs its built-in test image through each model and the face detector."""
        try:
            result = dict(self.engine.self_test())
        except Exception as exc:
            result = {"ok": False, "failed": f"the engine ({type(exc).__name__})", "simulated": False}
        result["at"] = time.time()
        self._self_test = result
        self._ready_at = (bool(result["ok"]), result["at"])
        return result

    def self_test_state(self):
        """The last self-test, for Settings and the waiting screens; run once if none yet."""
        return self._self_test or self.run_self_test()

    def analysis_starting(self):
        """After Confirm, Start analysis or Resume: the self-test runs before the next image (BU-12)."""
        self._need_test = True
        self._wake.set()

    def waiting_for_models(self):
        """True while images are queued but nothing can start because the self-test failed (BU-12)."""
        return self._waiting and bool(self.waiting_count()) and not self.running_image()

    def _work(self):
        while not self._stop.is_set():
            if not self.run_next():
                self._wake.wait(self.READY_CHECK_SECONDS if self._waiting else 2)   # BU-12: check again every 30 s
                self._wake.clear()

    def run_next(self):
        """Screen the next image in the queue. Returns False when the queue is empty, or when the screening models
        aren't available (BU-12: nothing starts, images stay Queued, the worker checks again every 30 s)."""
        if not self.conn.execute("SELECT 1 FROM evidence WHERE queue_status = 'queued' LIMIT 1").fetchone():
            self._waiting = False
            return False
        if self._need_test or self._waiting:     # self-test when an analysis starts, and every 30 s while waiting
            self._need_test = False
            self._waiting = not self.run_self_test()["ok"]
        else:                                     # before later images: are the models still loaded?
            self._waiting = not self.models_ready()
        if self._waiting:
            return False
        with db.Tx(self.conn) as c:
            row = c.execute("SELECT * FROM evidence WHERE queue_status = 'queued' ORDER BY queue_rank LIMIT 1").fetchone()
            if not row:
                return False
            now = db.utcnow()
            c.execute("UPDATE evidence SET queue_status = 'screening', stage = ?, started_at = ?, attempts = attempts + 1,"
                      " engine = ?, engine_settings = ? WHERE id = ?",
                      (STAGES[0], now, self.engine.name, json.dumps(self.engine.settings()), row["id"]))
            self.log(c, row["case_id"], "analysis_started", f"Analysis started for {ev_label(row['id'])}", row["id"], at=now)
        eid, cid = row["id"], row["case_id"]
        try:
            raw = Path(row["original_path"]).read_bytes()
            if hashlib.sha256(raw).hexdigest() != row["sha256"]:
                return self._fail(eid, cid, "the stored file no longer matches its SHA-256")

            def progress(stage, note=""):
                if self._cancel_asked(eid):
                    raise Cancelled
                self._stage_note = (eid, note)
                self.conn.execute("UPDATE evidence SET stage = ? WHERE id = ?", (stage, eid))

            for attempt in (1, 2, 3):
                # Integrity re-check (phase 3, decided 22 Dec): each attempt screens a fresh clone of the original;
                # afterwards the original must still match its registered SHA-256 and the working copy its own.
                Path(row["working_path"]).unlink(missing_ok=True)
                self.make_working_copy(raw, row["working_path"])    # Preprocess: the image's turn has come
                working_sha = self._file_sha(row["working_path"])
                try:
                    obs = self.engine.screen(raw, row["working_path"], progress)
                except ScreeningUnavailable:
                    return self._back_first_in_line(eid, cid, row["working_path"])
                except ScreeningRejected as exc:
                    return self._fail(eid, cid, str(exc))
                except Exception:
                    if row["attempts"] < 1 and not self._cancel_asked(eid):       # an error retries once (P4-C2)
                        self.conn.execute("UPDATE evidence SET queue_status = 'queued', stage = NULL WHERE id = ?", (eid,))
                        return True
                    return self._fail(eid, cid, "the models could not read this image (tried twice)")
                if self._file_sha(row["original_path"]) != row["sha256"]:
                    return self._fail(eid, cid, "integrity failure: the original changed during screening")
                if self._file_sha(row["working_path"]) == working_sha:
                    break
                with db.Tx(self.conn) as c:
                    self.log(c, cid, "screening_attempt_discarded", f"Attempt {attempt} for {ev_label(eid)} discarded: its "
                             "working copy changed during screening", eid)
            else:
                return self._fail(eid, cid, "Cannot be screened (its working copy changed during each of 3 attempts)")
            checks = self.file_checks(eid)                    # file history and pixel checks; never change the outcome
            data = obs.to_dict()
            result, reason, combined, strength = self.engine.decide(data)
            with db.Tx(self.conn) as c:
                if self._cancel_asked(eid):                   # asked after the last stage: still nothing is saved
                    raise Cancelled
                now = db.utcnow()
                c.execute("INSERT OR REPLACE INTO observations (evidence_id, case_id, data_json, created_at) VALUES (?,?,?,?)",
                          (eid, cid, json.dumps(data), now))
                for name, png in obs.plots.items():
                    c.execute("INSERT OR REPLACE INTO plots (evidence_id, name, png) VALUES (?,?,?)", (eid, name, png))
                c.execute("INSERT OR REPLACE INTO outcomes (evidence_id, case_id, outcome, reason, combined, strength, created_at)"
                          " VALUES (?,?,?,?,?,?,?)", (eid, cid, result, reason, combined, strength, now))
                c.execute("UPDATE evidence SET queue_status = 'screened', stage = NULL, finished_at = ? WHERE id = ?", (now, eid))
                if data["face"].get("found"):
                    image_node = c.execute("SELECT id FROM nodes WHERE evidence_id = ? AND kind = 'image'", (eid,)).fetchone()
                    face = c.execute("INSERT INTO nodes (case_id, kind, evidence_id, attrs_json, created_at) VALUES (?, 'face', ?, ?, ?)",
                                     (cid, eid, json.dumps({"box": data["face"].get("box")}), now)).lastrowid
                    hid = self.log(c, cid, "graph_updated", f"Face found in {ev_label(eid)}", eid, at=now)
                    if image_node:
                        c.execute("INSERT INTO edges (case_id, source_id, target_id, kind, method, confidence, history_id, created_at)"
                                  " VALUES (?,?,?, 'contains', ?, NULL, ?, ?)", (cid, image_node["id"], face, self.engine.name, hid, now))
                self.log(c, cid, "screening_finished", f"Screening finished for {ev_label(eid)}: {result}", eid, at=now)
            show_screening(ev_full(eid, cid), row["original_name"], data, checks["findings"], result, reason, combined, strength,
                           self.engine.thresholds(), simulated=self.engine.simulated)
        except Cancelled:                                       # BU-16: not analysed, and the next image starts
            return self._stop_cancelled(eid, cid)
        except Exception as exc:                                # never let one image stop the queue
            return self._fail(eid, cid, f"an unexpected error ({type(exc).__name__})")
        return True

    @staticmethod
    def _file_sha(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def _back_first_in_line(self, eid, cid, working_path):
        """BU-12: the models stopped mid-image. The image goes back to the queue first in line, not Failed; its try
        doesn't count, nothing half-saved is kept, and the queue waits for the readiness check to pass."""
        if self._cancel_asked(eid):
            self._stop_cancelled(eid, cid)
            self._ready_at, self._waiting = (False, time.time()), True
            return False
        Path(working_path).unlink(missing_ok=True)
        with db.Tx(self.conn) as c:
            first = c.execute("SELECT min(queue_rank) FROM evidence").fetchone()[0] or 1
            c.execute("UPDATE evidence SET queue_status = 'queued', stage = NULL, queue_rank = ?, "
                      "attempts = MAX(attempts - 1, 0) WHERE id = ?", (first - 1, eid))
            self.log(c, cid, "analysis_requeued", f"Analysis of {ev_label(eid)} stopped: the screening models aren't "
                     "available. It is back in the queue, first in line", eid)
        self._ready_at = (False, time.time())
        self._waiting = True
        return False

    def _fail(self, eid, cid, why):
        """Q8 (BU-02, decided 22 Dec): mark the image Failed and save its cause; no outcome is saved."""
        if self._cancel_asked(eid):                             # BU-16: cancelled, so not a failure
            return self._stop_cancelled(eid, cid)
        with db.Tx(self.conn) as c:
            now = db.utcnow()
            stage = c.execute("SELECT stage FROM evidence WHERE id = ?", (eid,)).fetchone()["stage"]
            c.execute("UPDATE evidence SET queue_status = 'failed', stage = NULL, failure = ?, failed_stage = ?, "
                      "finished_at = ? WHERE id = ?", (why, stage, now, eid))
            c.execute("DELETE FROM outcomes WHERE evidence_id = ?", (eid,))
            self.log(c, cid, "screening_failed", f"Screening failed for {ev_label(eid)}: {why}", eid, at=now)
        show(f"\nSCREENING FAILED  {ev_full(eid, cid)}: {why}. No outcome. This is not a clean result.\n")
        return True

    def retry(self, eid):
        """Retry a failed image (W07, W08): back to the end of the queue (BU-02)."""
        ev = self.evidence(eid)
        if ev["queue_status"] != "failed":
            raise Invalid("Only a failed image can be retried.")
        if self.case(ev["case_id"])["closed"]:
            raise Invalid("The case is closed. Reopen it first.")
        with db.Tx(self.conn) as c:
            rank = (c.execute("SELECT max(queue_rank) FROM evidence").fetchone()[0] or 0) + 1
            c.execute("UPDATE evidence SET queue_status = 'queued', queue_rank = ?, attempts = 0, failure = NULL, "
                      "failed_stage = NULL, stage = NULL WHERE id = ?", (rank, eid))
            self.log(c, ev["case_id"], "analysis_retried", f"Retry: {ev_label(eid)} is back at the end of the queue", eid)
        self._wake.set()

    # ------------------------------------------------------------------ P5 results

    def observation(self, eid):
        row = self.conn.execute("SELECT data_json FROM observations WHERE evidence_id = ?", (eid,)).fetchone()
        return json.loads(row["data_json"]) if row else None

    def outcome_of(self, eid):
        return self.conn.execute("SELECT * FROM outcomes WHERE evidence_id = ?", (eid,)).fetchone()

    def plot_names(self, eid):
        return {r["name"] for r in self.conn.execute("SELECT name FROM plots WHERE evidence_id = ?", (eid,))}

    def plot(self, eid, name):
        row = self.conn.execute("SELECT png FROM plots WHERE evidence_id = ? AND name = ?", (eid, name)).fetchone()
        return row["png"] if row else None

    # ------------------------------------------------------------------ P6 Decision & record

    def latest_decision(self, eid, case_id=None):
        """The newest decision counts (BE-10). With case_id: the decision saved in that case; a child case keeps its
        own decisions on inherited images, and the parent's stay as they were (BE-09)."""
        if case_id:
            return self.conn.execute("SELECT * FROM decisions WHERE evidence_id = ? AND case_id = ? ORDER BY id DESC LIMIT 1",
                                     (eid, case_id)).fetchone()
        return self.conn.execute("SELECT * FROM decisions WHERE evidence_id = ? ORDER BY id DESC LIMIT 1", (eid,)).fetchone()

    def undecided(self, cid):
        """Images in this case (own and inherited) that are undecided in this case: no decision yet, or the newest
        decision is Additional evidence requested (phase 5, decided 22 Dec). Such an image is decided again once
        the requested evidence is analysed."""
        out = []
        for e in self.lineage_evidence(cid):
            d = self.latest_decision(e["id"], cid)
            if not d or d["value"] == DECISIONS[2]:
                out.append(e)
        return out

    def latest_request(self, eid):
        return self.conn.execute("SELECT * FROM evidence_requests WHERE evidence_id = ? ORDER BY id DESC LIMIT 1", (eid,)).fetchone()

    def decide(self, eid, value, note="", case_id=None):
        """Save the investigator's decision on one image: who, when, notes; appended, newest counts (P6, BE-10).
        Saved in case_id (default: the image's own case). In a child case an inherited image is decided under the
        child; the parent's decision stays as it was (BE-09). A failed image can still be decided (Q8)."""
        ev = self.evidence(eid)
        cid = (case_id or ev["case_id"]).upper()
        if not any(e["id"] == eid for e in self.lineage_evidence(cid)):
            raise Invalid("That image isn't part of this case.")
        if value not in DECISIONS:
            raise Invalid("Choose a decision.")
        if self.case(cid)["closed"]:
            raise Invalid("The case is closed. Reopen it first.")
        if ev["queue_status"] not in ("screened", "failed"):
            raise Invalid("Only analysed images can be decided.")
        name = ev_label(eid) if ev["case_id"] == cid else ev_full(eid, ev["case_id"])
        with db.Tx(self.conn) as c:
            c.execute("INSERT INTO decisions (evidence_id, case_id, value, note, actor, decided_at) VALUES (?,?,?,?,?,?)",
                      (eid, cid, value, (note or "")[:2000], ACTOR, db.utcnow()))
            self.log(c, cid, "decision_saved", f"Decision on {name}: {value}", eid)

    def request_evidence(self, eid, items, other="", awaiting=False, case_id=None):
        """Save the request; the case is flagged Awaiting Additional Evidence (phase 5, BU-05). The flag clears
        when evidence is confirmed or the case closes. `awaiting` only changes the history wording (W09 button)."""
        ev = self.evidence(eid)
        cid = (case_id or ev["case_id"]).upper()
        if self.case(cid)["closed"]:
            raise Invalid("The case is closed. Reopen it first.")
        d = self.latest_decision(eid, cid)
        items = [i for i in items if i in REQUEST_ITEMS]
        with db.Tx(self.conn) as c:
            c.execute("INSERT INTO evidence_requests (evidence_id, case_id, reason, items_json, other, actor, requested_at)"
                      " VALUES (?,?,?,?,?,?,?)", (eid, cid, d["note"] if d else "", json.dumps(items), (other or "")[:300],
                                                ACTOR, db.utcnow()))
            c.execute("UPDATE cases SET awaiting = 1 WHERE id = ?", (cid,))
            self.log(c, cid, "evidence_requested", ("Saved as Awaiting Additional Evidence: " if awaiting else "Evidence requested: ")
                     + f"{ev_label(eid)}", eid)

    def save_notes(self, cid, notes):
        if self.case(cid)["closed"]:
            raise Invalid("The case is closed. Reopen it first.")
        with db.Tx(self.conn) as c:
            c.execute("UPDATE cases SET notes = ? WHERE id = ?", ((notes or "")[:4000], cid))
            self.log(c, cid, "notes_saved", "Case notes updated")

    def close(self, cid, final_decision, note=""):
        """Record final decision: the only status set by hand. The record becomes read-only."""
        if final_decision not in FINAL_DECISIONS:
            raise Invalid("Choose a final decision.")
        if self.case(cid)["closed"]:                        # the saved final decision is never replaced in place
            raise Invalid("The case is already closed. Reopen it first.")
        if self.status(cid) == "Pending Analysis":
            raise Invalid("Wait for the analysis to finish first.")
        if final_decision == "No Further Action":           # UB-02 (BU-01): every image needs a decision first
            left = self.undecided(cid)
            if left:                                    # W08 lists them, including any waiting for evidence
                names = "; ".join(ev_label(e["id"]) if e["case_id"] == cid else ev_full(e["id"], e["case_id"])
                                  for e in left)
                raise Invalid(f"Not available yet: {len(left)} image{'s' * (len(left) != 1)} still "
                              f"need{'s' * (len(left) == 1)} a decision ({names}).")
        with db.Tx(self.conn) as c:
            now = db.utcnow()
            c.execute("UPDATE cases SET closed = 1, final_decision = ?, final_note = ?, decided_at = ?, awaiting = 0 WHERE id = ?",
                      (final_decision, (note or "")[:2000], now, cid))
            self.log(c, cid, "case_closed", f"Final decision recorded: {final_decision}. Case closed", at=now)
        self.keep_final_report(cid)
        self.remove_working_copies(cid)                     # BE-12: originals stay

    # ------------------------------------------------------------------ P7 Reports

    def image_report(self, eid):
        """W08 Download JSON: the report for one Evidence ID (P7-F)."""
        e = self.evidence(eid)
        o, d, r = self.outcome_of(eid), self.latest_decision(eid), self.latest_request(eid)
        with db.Tx(self.conn) as c:
            self.log(c, e["case_id"], "report_exported", f"Image report exported for {ev_label(eid)} (JSON)", eid)
        return {"generated_at": db.utcnow(), "engine": self.engine.settings(), "case_id": e["case_id"],
                "evidence_id": ev_full(eid, e["case_id"]), "key": eid,
                "failure": e["failure"] if e["queue_status"] == "failed" else None, "file": e["original_name"], "format": e["format"], "size_bytes": e["size_bytes"],
                "dimensions": [e["width"], e["height"]], "sha256": e["sha256"], "received_at": e["added_at"],
                "requested_for": e["requested_for"], "exif": json.loads(e["exif_json"]),
                "metadata_flags": json.loads(e["flags_json"]), "screening_status": e["queue_status"],
                "observation": self.observation(eid), "outcome": dict(o) if o else None,
                "decisions": [dict(x) for x in self.conn.execute("SELECT * FROM decisions WHERE evidence_id = ? ORDER BY id", (eid,))],
                "evidence_request": dict(r) if r else None, "examination": self.exam(eid, e["case_id"]),
                "cannot_be_settled_from_the_photo": dict(NEEDS_OUTSIDE)}

    def report(self, cid):
        out = self.build_report(cid)
        with db.Tx(self.conn) as c:
            self.log(c, cid, "report_exported", "Report exported (JSON)")
        return out

    def build_report(self, cid):
        row = self.case(cid)
        evs = []
        referred = row["closed"] and row["final_decision"] == "Refer for examination"
        for e in self.lineage_evidence(cid):
            o = self.outcome_of(e["id"])
            d = self.latest_decision(e["id"], cid)
            r = self.latest_request(e["id"])
            evs.append({"evidence_id": ev_full(e["id"], e["case_id"]), "key": e["id"], "case_id": e["case_id"],
                        "inherited_from": e["case_id"] if e["case_id"] != cid else None,
                        "failure": e["failure"] if e["queue_status"] == "failed" else None,
                        "decision_text": d["value"] if d else (NOT_REVIEWED if referred else "No decision yet"),
                        "file": e["original_name"], "format": e["format"],
                        "size_bytes": e["size_bytes"], "dimensions": [e["width"], e["height"]], "sha256": e["sha256"],
                        "received_at": e["added_at"], "requested_for": e["requested_for"],
                        "exif": json.loads(e["exif_json"]), "metadata_flags": json.loads(e["flags_json"]),
                        "screening_status": e["queue_status"], "screened_with": json.loads(e["engine_settings"] or "null"),
                        "observation": self.observation(e["id"]),
                        "outcome": dict(o) if o else None, "decision": dict(d) if d else None,
                        "evidence_request": dict(r) if r else None, "examination": self.exam(e["id"], cid)})
        history = [dict(h) for h in self.conn.execute("SELECT at, actor, action, evidence_id, detail FROM history WHERE case_id = ? ORDER BY id", (cid,))]
        return {"generated_at": db.utcnow(), "engine": self.engine.settings(),
                "case_question": self.question(cid), "pending_work": self.pending_work(cid),
                "cannot_be_settled_from_the_photo": dict(NEEDS_OUTSIDE), "final_report_versions": self.final_reports(cid),
                "note": "Screening by the " + self.engine.name + " engine." + (" Results are simulated, not evidence." if self.engine.simulated else ""),
                "thresholds": self.engine.thresholds(),
                "case": {"id": row["id"], "title": row["title"], "description": row["description"], "status": self.status(cid),
                         "parent": row["parent_id"], "children": self.children(cid), "created_at": row["created_at"],
                         "final_decision": row["final_decision"], "final_note": row["final_note"], "decided_at": row["decided_at"],
                         "notes": row["notes"]},
                "evidence": evs, "history": history}
