"""The examination around the AI screening (gaps board, 22 Dec 2026): the case question, the claimed source, the
guided scene checklist, evidence for and against, related copies, the second reviewer and kept final reports.

The app never adds these up into a verdict. The investigator decides; the lists only put the points side by side.
"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from . import db, file_checks, pixel_checks

POSSIBILITIES = ("The photo is authentic: a real photo that was not changed in a way that matters to the question.",
                 "The photo is not authentic: AI-made, face-swapped or edited in a way that matters to the question.")
SOURCES = ("Straight from a camera or phone", "Sent through a messaging or social app", "Screenshot", "Not known")
ANSWERS = ("Yes", "No", "Not sure", "Does not apply")
# Every question is worded so that "Yes" fits an authentic photo and "No" speaks against it.
CHECKLIST = (
    ("light", "Light and shadows", "Do light, shadows, colour and reflections agree across the photo?"),
    ("scale", "Perspective and scale", "Do sizes, angles and distances make sense?"),
    ("focus", "Focus and lens", "Do blur, depth and lens distortion agree across the photo?"),
    ("skin", "Hair and skin", "Do hair, skin texture and places where skin touches things look natural?"),
    ("hands", "Hands, ears and teeth", "Do hands, fingers, ears and teeth look natural?"),
    ("background", "Background", "Are background lines, objects and writing whole and readable?"),
    ("physics", "Time, place and physics", "Do the season, place, clothing and physics fit together?"),
    ("marks", "Visible AI marks", "Are the corners and edges free of AI logos, badges and odd crops?"),
    ("document", "Document or screenshot", "For a payment slip, ID card or chat: do fonts, spacing, numbers and totals line up?"),
    ("staged", "Staged scene", "Does information from outside the photo (witness, place, other photos) fit this scene?"),
)
VERDICTS = ("Agree", "Disagree")
NEEDS_OUTSIDE = (
    ("Exact camera match", "Needs sample photos from the suspected phone or camera."),
    ("First source online", "Needs an internet search. Do not upload case photos without permission."),
    ("Staged scene", "Needs scene details, witnesses or other photos."),
    ("Hidden AI watermarks", "Marks such as SynthID need the AI company's own checker."),
    ("Proof that it is real", "No tool can give this. Some manipulation may not be detectable."),
)
CHECKS_VERSION = 1
SIMILAR = 10                    # dHash bits that may differ, out of 64


class ExamMixin:
    """Backend methods for the examination. Records are append-only and the newest counts, like decisions."""

    # ------------------------------------------------------------------ saved records

    def _open_case(self, cid):
        row = self.case(cid)
        if row["closed"]:
            raise self.Invalid("The case is closed. Reopen it first.")
        return row["id"]

    def _image_in(self, eid, cid):
        ev = self.evidence(eid)
        cid = self._open_case(cid or ev["case_id"])
        if not any(e["id"] == eid for e in self.lineage_evidence(cid)):
            raise self.Invalid("That image isn't part of this case.")
        return cid

    def _save_record(self, cid, eid, kind, data, text, actor):
        with db.Tx(self.conn) as c:
            c.execute("INSERT INTO exam_records (case_id, evidence_id, kind, data_json, actor, created_at) VALUES (?,?,?,?,?,?)",
                      (cid, eid, kind, json.dumps(data), actor, db.utcnow()))
            self.log(c, cid, f"{kind}_saved", text, eid)

    def exam_record(self, kind, cid, eid=None, any_case=False):
        """The newest record of one kind. any_case: a child case also sees what its parent recorded on an inherited image."""
        where, args = ("evidence_id = ?", [eid]) if eid else ("evidence_id IS NULL", [])
        sql = f"SELECT * FROM exam_records WHERE kind = ? AND {where} {{}} ORDER BY id DESC LIMIT 1"
        row = self.conn.execute(sql.format("AND case_id = ?"), [kind, *args, cid]).fetchone()
        if not row and any_case:
            row = self.conn.execute(sql.format(""), [kind, *args]).fetchone()
        return {**json.loads(row["data_json"]), "actor": row["actor"], "at": row["created_at"], "case_id": row["case_id"],
                "id": row["id"]} if row else None

    def question(self, cid):
        """The case question; a child case uses its parent's until it has its own."""
        while cid:
            found = self.exam_record("question", cid)
            if found:
                return found
            cid = self.case(cid)["parent_id"]
        return None

    def save_question(self, cid, question):
        cid, question = self._open_case(cid), (question or "").strip()[:1000]
        if not question:
            raise self.Invalid("Write what must be checked, and why.")
        self._save_record(cid, None, "question", {"question": question, "possibilities": list(POSSIBILITIES)},
                          f"Case question set: {question[:200]}", self.actor)

    def save_checklist(self, eid, cid, source, answers):
        cid = self._image_in(eid, cid)
        if source and source not in SOURCES:
            raise self.Invalid("Choose a claimed source from the list.")
        saved = {}
        for key, title, _ in CHECKLIST:
            item = (answers or {}).get(key) or {}
            answer, note = item.get("answer") or "", str(item.get("note") or "").strip()[:500]
            if answer and answer not in ANSWERS:
                raise self.Invalid(f"Choose an answer from the list for {title}.")
            if note and not answer:
                raise self.Invalid(f"Choose an answer for {title}, or clear its note.")
            if answer:
                saved[key] = {"answer": answer, "note": note}
        if not saved and not source:
            raise self.Invalid("Answer at least one question.")
        self._save_record(cid, eid, "checklist", {"source": source or "", "answers": saved},
                          f"Scene checklist saved for {self.label(eid)}: {len(saved)} of {len(CHECKLIST)} answered", self.actor)

    def save_review(self, eid, cid, reviewer, verdict, note):
        """A second person agrees or disagrees with the newest decision. Both names are kept. The app has no sign-in,
        so the reviewer's name is typed, and the history says so."""
        cid = self._image_in(eid, cid)
        decision = self.latest_decision(eid, cid)
        reviewer, note = " ".join((reviewer or "").split())[:80], (note or "").strip()[:2000]
        if not decision:
            raise self.Invalid("Save a decision on this image first. The second reviewer checks that decision.")
        if verdict not in VERDICTS:
            raise self.Invalid("Choose Agree or Disagree.")
        if not reviewer:
            raise self.Invalid("Enter the second reviewer's name.")
        if reviewer.casefold() == " ".join(decision["actor"].split()).casefold():
            raise self.Invalid("The second reviewer must be a different person from the investigator.")
        if verdict == "Disagree" and not note:
            raise self.Invalid("Write why the second reviewer disagrees.")
        self._save_record(cid, eid, "review", {"reviewer": reviewer, "verdict": verdict, "note": note, "decision_id": decision["id"],
                                               "decision": decision["value"], "investigator": decision["actor"]},
                          f"Second review of {self.label(eid)} by {reviewer} (typed name): {verdict} with {decision['value']}", reviewer)

    def review(self, eid, cid):
        r, d = self.exam_record("review", cid, eid), self.latest_decision(eid, cid)
        return {**r, "current": bool(d and d["id"] == r["decision_id"])} if r else None

    # ------------------------------------------------------------------ file and pixel checks

    def file_checks(self, eid):
        """Saved file and pixel checks. Images screened by an earlier version are checked the first time they are opened."""
        row = self.conn.execute("SELECT data_json FROM file_checks WHERE evidence_id = ?", (eid,)).fetchone()
        if row and json.loads(row["data_json"]).get("version") == CHECKS_VERSION:
            return json.loads(row["data_json"])
        with self._exam_lock:
            row = self.conn.execute("SELECT data_json FROM file_checks WHERE evidence_id = ?", (eid,)).fetchone()
            if row and json.loads(row["data_json"]).get("version") == CHECKS_VERSION:
                return json.loads(row["data_json"])
            return self._examine(eid)

    def _examine(self, eid):
        ev = self.evidence(eid)
        failed = lambda why: {"version": 0, "facts": {}, "findings": [file_checks.finding("file", "File checks", "unknown", why)]}
        try:
            raw = Path(ev["original_path"]).read_bytes()
        except OSError:
            return failed("The stored original could not be read, so the file was not checked.")
        if hashlib.sha256(raw).hexdigest() != ev["sha256"]:
            return failed("The stored file no longer matches its SHA-256, so it was not checked.")
        data, plots = {"version": CHECKS_VERSION, "facts": {}, "findings": []}, {}
        received = datetime.fromisoformat(ev["added_at"]).astimezone(timezone.utc).replace(tzinfo=None)
        for title, check in (("File checks", lambda: file_checks.inspect(raw, ev["original_name"], received)),
                             ("Pixel checks", lambda: pixel_checks.inspect(raw, data["facts"].get("camera", "")))):
            try:
                found, images = check()
            except Exception as exc:               # an odd file must not stop screening, and must not look clean
                print(f"{title} failed for {eid}: {type(exc).__name__}: {exc}", flush=True)
                found, images = {"facts": {}, "findings": [file_checks.finding(title.lower().replace(" ", "_"), title, "unknown",
                                 "Could not be completed for this file. That is not a clean result.")]}, {}
            data["facts"].update(found["facts"])
            data["findings"] += found["findings"]
            plots.update(images)
        with db.Tx(self.conn) as c:
            if c.execute("SELECT 1 FROM evidence WHERE id = ?", (eid,)).fetchone():
                c.execute("INSERT OR REPLACE INTO file_checks (evidence_id, data_json, created_at) VALUES (?,?,?)",
                          (eid, json.dumps(data), db.utcnow()))
                for name, png in plots.items():
                    c.execute("INSERT OR REPLACE INTO plots (evidence_id, name, png) VALUES (?,?,?)", (eid, name, png))
        return data

    # ------------------------------------------------------------------ copies in the same case

    def similar_images(self, eid, cid):
        """Other images in this case that look alike, with what differs. A suggestion only: the investigator confirms or
        rejects it, no image's result changes, and which copy came first is never guessed."""
        me, mine, out = self.evidence(eid), self.file_checks(eid)["facts"], []
        for other in self.lineage_evidence(cid):
            facts = self.file_checks(other["id"])["facts"] if other["id"] != eid else {}
            if not facts.get("dhash") or not mine.get("dhash"):
                continue
            distance = file_checks.hash_distance(mine["dhash"], facts["dhash"])
            shape = abs(mine["width"] / mine["height"] - facts["width"] / facts["height"]) / (mine["width"] / mine["height"])
            if distance > SIMILAR or shape > 0.05:
                continue
            describe = lambda e, f: {"Format": e["format"], "Dimensions": f"{f['width']} × {f['height']}",
                                     "File size": f"{e['size_bytes'] / 1024:,.0f} KB", "Camera data": f.get("camera") or "none",
                                     "Capture time": f.get("captured") or "none",
                                     "JPEG tables": (f"standard, quality {f['jpeg_quality']}" if f.get("jpeg_quality") else "own tables")
                                     if e["format"] == "JPEG" else "not a JPEG"}
            a, b = describe(me, mine), describe(other, facts)
            pair = self.exam_record("copy", cid, ":".join(sorted((eid, other["id"]))))
            out.append({"id": other["id"], "case_id": other["case_id"], "name": other["original_name"], "distance": distance,
                        "rows": [{"what": k, "this": a[k], "other": b[k], "same": a[k] == b[k]} for k in a],
                        "answer": pair})
        return out

    def same_file(self, eid, cid):
        """The identical file (same SHA-256) in other cases. Only a pointer: no result or decision is carried over."""
        here, out = {e["id"] for e in self.lineage_evidence(cid)}, []
        for e in self.conn.execute("SELECT * FROM evidence WHERE sha256 = ? AND id != ? AND queue_status != 'removed' ORDER BY added_at",
                                   (self.evidence(eid)["sha256"], eid)):
            if e["id"] not in here:
                o, d = self.outcome_of(e["id"]), self.latest_decision(e["id"], e["case_id"])
                out.append({"id": e["id"], "case_id": e["case_id"], "label": self.full_label(e["id"], e["case_id"]),
                            "name": e["original_name"], "outcome": o["outcome"] if o else None, "decision": d["value"] if d else None})
        return out

    def save_copy(self, eid, cid, other, answer, note=""):
        cid = self._image_in(eid, cid)
        self._image_in(other, cid)
        if eid == other or answer not in ("Same photo", "Different photo"):
            raise self.Invalid("Choose Same photo or Different photo.")
        pair = ":".join(sorted((eid, other)))
        self._save_record(cid, pair, "copy", {"answer": answer, "note": (note or "").strip()[:500]},
                          f"{self.label(eid)} and {self.label(other)}: {answer}", self.actor)

    def difference_picture(self, eid, other):
        a, b = (self.evidence(x) for x in (eid, other))
        if a["case_id"] != b["case_id"] and not any(
                {eid, other} <= {e["id"] for e in self.lineage_evidence(c)} for c in (a["case_id"], b["case_id"])):
            raise KeyError(other)
        with Image.open(a["original_path"]) as x, Image.open(b["original_path"]) as y:
            return file_checks.picture_difference(x, y)

    # ------------------------------------------------------------------ evidence for and against

    def exam(self, eid, cid):
        """Everything the investigator has on one image, and the points for and against each possibility."""
        obs, out = self.observation(eid), self.outcome_of(eid)
        checks = self.file_checks(eid)
        saved = self.exam_record("checklist", cid, eid, any_case=True) or {"source": "", "answers": {}}
        points = {"altered": [], "authentic": [], "check": []}
        add = lambda side, origin, text: points[side].append({"from": origin, "text": text})
        checked = (obs or {}).get("details", {}).get("checks")
        if checked:
            tag = " Not proof: read what this check cannot do."
            for c in checked:
                side = {"signal": "altered", "low": "authentic"}.get(c["finding"], "check")
                weak = " Weak support: new kinds of fakes are missed." if side == "authentic" else tag if side == "altered" else ""
                add(side, "AI models", f"{c['question']} {c['finding_text']}. {c['detail']}{weak}")
        elif obs:
            votes = {}
            for m in obs["models"]:
                votes.setdefault(m["vote"], []).append(m["name"])
            total = len(obs["models"])
            who = lambda names: f"{len(names)} of {total} models ({', '.join(names)})"
            tag = " Simulated result." if self.evidence(eid)["engine"] == "stub" else " Not yet tested on labelled photos."
            if votes.get("Signal"):
                add("altered", "AI models", f"{who(votes['Signal'])} gave a signal.{tag}")
            if votes.get("Low signal"):
                add("authentic", "AI models", f"{who(votes['Low signal'])} gave a low signal. Weak support: models miss new kinds of fakes.{tag}")
            if votes.get("Uncertain"):
                add("check", "AI models", f"{who(votes['Uncertain'])} gave no clear answer.")
            for f in obs.get("details", {}).get("other_faces", []):
                if f["vote"] == "Signal":
                    add("altered", "AI models", f"Face {f['face']} on its own gave a signal.{tag}")
        elif out is None:
            add("check", "AI models", "No result: screening did not finish. This is not a clean result.")
        for f in checks["findings"]:
            if f["points"]:
                add(f["points"], "File" if f["id"] not in ("copied",) else "Pixels", f["text"])
            elif f["state"] == "look":
                add("check", "File", f"{f['title']}: {f['text']}")
        fit = file_checks.source_fit(saved["source"], checks["facts"]) if saved["source"] and checks["facts"] else None
        if fit and fit[0] == "look":
            add("check", "Claimed source", f"{saved['source']}. {fit[1]}")
        for key, title, _ in CHECKLIST:
            a = saved["answers"].get(key)
            side = {"Yes": "authentic", "No": "altered", "Not sure": "check"}.get(a["answer"]) if a else None
            if side:
                add(side, "Investigator", f"{title}: {a['answer'].lower()}" + (f". {a['note']}" if a["note"] else "."))
        return {"checks": checks["findings"], "facts": checks["facts"], "source": saved["source"],
                "source_fit": {"state": fit[0], "text": fit[1]} if fit else None, "answers": saved["answers"],
                "checklist_by": saved.get("actor"), "checklist_at": saved.get("at"), "answered": len(saved["answers"]),
                "questions": len(CHECKLIST), "points": points, "review": self.review(eid, cid),
                "copies": self.similar_images(eid, cid), "same_file": self.same_file(eid, cid),
                "faces": (obs or {}).get("details", {}).get("faces") or (obs or {}).get("details", {}).get("other_faces", []),
                "needs_outside": [{"title": t, "text": x} for t, x in NEEDS_OUTSIDE]}

    def pending_work(self, cid):
        """What a reader of the report should know was not done."""
        out, evs = [], self.lineage_evidence(cid)
        names = lambda rows: ", ".join(self.label(e["id"]) if e["case_id"] == cid else self.full_label(e["id"], e["case_id"]) for e in rows)
        if not self.question(cid):
            out.append("The case question is not written.")
        for text, rows in (
                ("No screening result", [e for e in evs if not self.outcome_of(e["id"])]),
                ("No decision", [e for e in evs if not self.latest_decision(e["id"], cid)]),
                ("Scene checklist not complete", [e for e in evs if len((self.exam_record("checklist", cid, e["id"], True) or {"answers": {}})
                                                                       ["answers"]) < len(CHECKLIST)]),
                ("No second review of the current decision", [e for e in evs if self.latest_decision(e["id"], cid)
                                                              and not (self.review(e["id"], cid) or {}).get("current")])):
            if rows:
                out.append(f"{text}: {names(rows)}.")
        return out

    # ------------------------------------------------------------------ kept final reports

    def keep_final_report(self, cid):
        """Each time a case closes, its report is kept as the next version. Earlier versions are never changed."""
        text = json.dumps(self.build_report(cid), indent=2)
        with db.Tx(self.conn) as c:
            n = c.execute("SELECT count(*) FROM final_reports WHERE case_id = ?", (cid,)).fetchone()[0] + 1
            c.execute("INSERT INTO final_reports (case_id, version, data_json, sha256, created_at) VALUES (?,?,?,?,?)",
                      (cid, n, text, hashlib.sha256(text.encode()).hexdigest(), db.utcnow()))
            self.log(c, cid, "final_report_kept", f"Final report version {n} kept")

    def final_reports(self, cid):
        return [dict(r) for r in self.conn.execute("SELECT version, sha256, created_at FROM final_reports WHERE case_id = ? ORDER BY version", (cid,))]

    def final_report(self, cid, version):
        row = self.conn.execute("SELECT data_json FROM final_reports WHERE case_id = ? AND version = ?", (cid, version)).fetchone()
        if not row:
            raise KeyError(f"{cid} report version {version}")
        return row["data_json"]
