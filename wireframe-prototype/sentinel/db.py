"""SQLite storage for Sentinel Vision (data model decided 21 Dec 2026, Backend board P4-C3).

Case records live in tables (cases, evidence, outcomes, decisions, history). How the AI links
images is a graph kept in the same file as two more tables, nodes and edges. Times are stored
in UTC (ISO 8601) and shown in IST. History, decisions and edges are append-only.
"""
import re
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS counters (
  name  TEXT PRIMARY KEY,
  value INTEGER NOT NULL
);

-- P0 Case creation. Status and the other Q1 fields are worked out, never stored (P0-C2).
CREATE TABLE IF NOT EXISTS cases (
  id             TEXT PRIMARY KEY,                -- CASE-001, assigned on Create case (Q11)
  seq            INTEGER NOT NULL UNIQUE,
  title          TEXT NOT NULL CHECK (length(trim(title)) > 0),   -- required (Q5)
  description    TEXT NOT NULL DEFAULT '',                         -- optional (Q5)
  parent_id      TEXT REFERENCES cases(id),       -- child case of a Closed case (Q4)
  created_at     TEXT NOT NULL,
  closed         INTEGER NOT NULL DEFAULT 0,      -- only status set by hand: Record final decision
  final_decision TEXT,
  final_note     TEXT NOT NULL DEFAULT '',
  decided_at     TEXT,
  notes          TEXT NOT NULL DEFAULT '',
  awaiting       INTEGER NOT NULL DEFAULT 0,      -- saved as Awaiting Additional Evidence (W09)
  deleted_at     TEXT,                            -- BU-15: deleted by hand (W02b); the row and history stay
  deleted_by     TEXT
);

-- P1 Intake & validation: files wait here, checked, until the one confirm in W05 (Q13).
CREATE TABLE IF NOT EXISTS staging (
  id            TEXT PRIMARY KEY,
  case_id       TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
  session       TEXT NOT NULL DEFAULT '',          -- one open Upload page; duplicates are checked within it
  original_name TEXT NOT NULL,
  path          TEXT NOT NULL,
  sha256        TEXT NOT NULL,
  size_bytes    INTEGER NOT NULL,
  format        TEXT,
  width         INTEGER,
  height        INTEGER,
  ok            INTEGER NOT NULL,
  problem       TEXT,
  created_at    TEXT NOT NULL
);

-- P2 Evidence registration + P4-C4 queue state (one queue, one image at a time, no runs).
CREATE TABLE IF NOT EXISTS evidence (
  id              TEXT PRIMARY KEY,               -- EV-001 (format still open, Q25)
  seq             INTEGER NOT NULL UNIQUE,
  case_id         TEXT NOT NULL REFERENCES cases(id),   -- set at registration, never changes
  requested_for   TEXT REFERENCES evidence(id),   -- added for an evidence request (P2-C, proposed)
  original_name   TEXT NOT NULL,
  format          TEXT NOT NULL,
  size_bytes      INTEGER NOT NULL,
  width           INTEGER,
  height          INTEGER,
  sha256          TEXT NOT NULL,                  -- of the original bytes, before any change
  exif_json       TEXT NOT NULL DEFAULT '{}',
  flags_json      TEXT NOT NULL DEFAULT '[]',     -- metadata warnings, not proof
  original_path   TEXT NOT NULL,
  working_path    TEXT NOT NULL,
  added_at        TEXT NOT NULL,
  queue_status    TEXT NOT NULL CHECK (queue_status IN
                    ('queued', 'screening', 'screened', 'failed', 'paused', 'removed')),
  queue_rank      REAL NOT NULL,
  stage           TEXT,
  started_at      TEXT,
  finished_at     TEXT,
  failure         TEXT,
  attempts        INTEGER NOT NULL DEFAULT 0,
  engine          TEXT,
  engine_settings TEXT,                           -- model settings each image was screened with
  cancel_requested INTEGER NOT NULL DEFAULT 0     -- BU-16: Cancel analysis was asked while this image is being screened
);
CREATE INDEX IF NOT EXISTS evidence_by_case ON evidence (case_id, seq);
CREATE INDEX IF NOT EXISTS evidence_queue ON evidence (queue_status, queue_rank);

-- P4 Screening output for one image (Step A observation), keyed by Evidence ID so a retry
-- can never save an image twice.
CREATE TABLE IF NOT EXISTS observations (
  evidence_id TEXT PRIMARY KEY REFERENCES evidence(id),
  case_id     TEXT NOT NULL REFERENCES cases(id),
  data_json   TEXT NOT NULL,
  created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plots (
  evidence_id TEXT NOT NULL REFERENCES evidence(id),
  name        TEXT NOT NULL,
  png         BLOB NOT NULL,
  PRIMARY KEY (evidence_id, name)
);

-- P5 Outcome & results.
CREATE TABLE IF NOT EXISTS outcomes (
  evidence_id TEXT PRIMARY KEY REFERENCES evidence(id),
  case_id     TEXT NOT NULL REFERENCES cases(id),
  outcome     TEXT NOT NULL CHECK (outcome IN ('No Strong Signal', 'Inconclusive', 'Flag for Review')),
  reason      TEXT NOT NULL,
  combined    REAL,
  strength    TEXT,
  created_at  TEXT NOT NULL
);

-- P6 Decision & record: kept apart from the AI outcome; append-only, newest wins.
CREATE TABLE IF NOT EXISTS decisions (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  evidence_id TEXT NOT NULL REFERENCES evidence(id),
  case_id     TEXT NOT NULL REFERENCES cases(id),
  value       TEXT NOT NULL CHECK (value IN
                ('Refer for examination', 'No Further Action', 'Additional evidence requested')),
  note        TEXT NOT NULL DEFAULT '',
  actor       TEXT NOT NULL,
  decided_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence_requests (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  evidence_id  TEXT NOT NULL REFERENCES evidence(id),
  case_id      TEXT NOT NULL REFERENCES cases(id),
  reason       TEXT NOT NULL DEFAULT '',
  items_json   TEXT NOT NULL DEFAULT '[]',
  other        TEXT NOT NULL DEFAULT '',
  actor        TEXT NOT NULL,
  requested_at TEXT NOT NULL
);

-- Case history: append-only log of who did what, and when (P0-C2).
CREATE TABLE IF NOT EXISTS history (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  case_id     TEXT NOT NULL REFERENCES cases(id),
  at          TEXT NOT NULL,
  actor       TEXT NOT NULL,
  action      TEXT NOT NULL,
  evidence_id TEXT,
  detail      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS history_by_case ON history (case_id, id);

-- Evidence graph (P4-C3): one graph per case, never crossing cases.
CREATE TABLE IF NOT EXISTS nodes (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  case_id     TEXT NOT NULL REFERENCES cases(id),
  kind        TEXT NOT NULL CHECK (kind IN ('image', 'face', 'region')),
  evidence_id TEXT REFERENCES evidence(id),
  attrs_json  TEXT NOT NULL DEFAULT '{}',
  created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edges (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  case_id     TEXT NOT NULL REFERENCES cases(id),
  source_id   INTEGER NOT NULL REFERENCES nodes(id),
  target_id   INTEGER NOT NULL REFERENCES nodes(id),
  kind        TEXT NOT NULL CHECK (kind IN ('contains', 'same_source', 'same_device', 'taken_before',
                'conflicts_with', 'derived_from', 'same_person', 'overlaps',
                'copy', 'near_copy', 'face_from', 'background_from')),   -- case pass links (BE-15)
  method      TEXT NOT NULL,
  confidence  REAL,
  history_id  INTEGER REFERENCES history(id),
  created_at  TEXT NOT NULL
);

-- Gaps board (22 Dec): what people record about the examination. kind: question (whole case), checklist, review,
-- copy (evidence_id is the pair "a:b", so it has no foreign key). Append-only, newest wins.
CREATE TABLE IF NOT EXISTS exam_records (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  case_id     TEXT NOT NULL REFERENCES cases(id),
  evidence_id TEXT,
  kind        TEXT NOT NULL CHECK (kind IN ('question', 'checklist', 'review', 'copy')),
  data_json   TEXT NOT NULL,
  actor       TEXT NOT NULL,
  created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS exam_by_image ON exam_records (evidence_id, kind, id);
-- File and pixel checks on the original. Worked out from the file, so they can be made again.
CREATE TABLE IF NOT EXISTS file_checks (
  evidence_id TEXT PRIMARY KEY REFERENCES evidence(id),
  data_json   TEXT NOT NULL,
  created_at  TEXT NOT NULL
);
-- The report as it stood each time the case was closed.
CREATE TABLE IF NOT EXISTS final_reports (
  case_id    TEXT NOT NULL REFERENCES cases(id),
  version    INTEGER NOT NULL,
  data_json  TEXT NOT NULL,
  sha256     TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (case_id, version)
);

-- Rules the database enforces itself.
CREATE TRIGGER IF NOT EXISTS exam_records_no_update BEFORE UPDATE ON exam_records
  BEGIN SELECT RAISE(ABORT, 'examination records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS final_reports_no_update BEFORE UPDATE ON final_reports
  BEGIN SELECT RAISE(ABORT, 'kept final reports are never changed'); END;
CREATE TRIGGER IF NOT EXISTS history_no_update BEFORE UPDATE ON history
  BEGIN SELECT RAISE(ABORT, 'case history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS history_no_delete BEFORE DELETE ON history
  BEGIN SELECT RAISE(ABORT, 'case history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS decisions_no_update BEFORE UPDATE ON decisions
  BEGIN SELECT RAISE(ABORT, 'decisions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS edges_no_update BEFORE UPDATE ON edges
  BEGIN SELECT RAISE(ABORT, 'edges are never overwritten'); END;
CREATE TRIGGER IF NOT EXISTS evidence_case_fixed BEFORE UPDATE OF case_id ON evidence
  BEGIN SELECT RAISE(ABORT, 'an Evidence ID stays linked to its Case ID'); END;
CREATE TRIGGER IF NOT EXISTS requested_for_same_case BEFORE INSERT ON evidence
  WHEN NEW.requested_for IS NOT NULL AND (SELECT case_id FROM evidence WHERE id = NEW.requested_for) IS NOT NEW.case_id
  BEGIN SELECT RAISE(ABORT, 'requested for must be evidence in the same case'); END;
CREATE TRIGGER IF NOT EXISTS edges_same_case BEFORE INSERT ON edges
  WHEN (SELECT case_id FROM nodes WHERE id = NEW.source_id) IS NOT NEW.case_id
    OR (SELECT case_id FROM nodes WHERE id = NEW.target_id) IS NOT NEW.case_id
  BEGIN SELECT RAISE(ABORT, 'no edge crosses cases'); END;
"""


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def to_epoch(iso):
    return datetime.fromisoformat(iso).timestamp() if iso else None


def connect(path):
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)  # autocommit; explicit BEGIN for transactions
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def backup_before_upgrade(conn, path):
    """Copy an older database next to itself before init changes it. Older code can't save outcomes afterwards."""
    old = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'outcomes'").fetchone()
    if not old or "No Strong Signal" in old[0]:
        return None
    target = Path(f"{path}.before-upgrade")
    if not target.exists():                      # never replace an earlier copy
        part = Path(f"{target}.part")
        part.unlink(missing_ok=True)
        copy = sqlite3.connect(part)
        try:
            conn.backup(copy)
        finally:
            copy.close()
        part.replace(target)
        print(f"Older database copied to {target} before the upgrade", flush=True)
    return target


def init(path):
    conn = connect(path)
    backup_before_upgrade(conn, path)
    conn.executescript(SCHEMA)
    if "session" not in {r["name"] for r in conn.execute("PRAGMA table_info(staging)")}:
        conn.execute("ALTER TABLE staging ADD COLUMN session TEXT NOT NULL DEFAULT ''")
    if "failed_stage" not in {r["name"] for r in conn.execute("PRAGMA table_info(evidence)")}:
        conn.execute("ALTER TABLE evidence ADD COLUMN failed_stage TEXT")      # Q8: where screening failed
    if "cancel_requested" not in {r["name"] for r in conn.execute("PRAGMA table_info(evidence)")}:
        conn.execute("ALTER TABLE evidence ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0")   # BU-16
    outcomes_sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'outcomes'").fetchone()[0]
    if "No Strong Signal" not in outcomes_sql:   # BU-18 (Q19): Title Case outcomes; saved rows are renamed, history is not
        create = re.search(r"CREATE TABLE IF NOT EXISTS outcomes \(.*?\n\);", SCHEMA, re.S).group(0)
        conn.executescript("BEGIN IMMEDIATE;\n" + create.replace("IF NOT EXISTS outcomes (", "outcomes_new (") + "\n"
                           "INSERT INTO outcomes_new SELECT evidence_id, case_id, CASE lower(outcome) "
                           "WHEN 'no strong signal' THEN 'No Strong Signal' WHEN 'flag for review' THEN 'Flag for Review' "
                           "ELSE outcome END, reason, combined, strength, created_at FROM outcomes;\n"
                           "DROP TABLE outcomes;\nALTER TABLE outcomes_new RENAME TO outcomes;\nCOMMIT;")
    edges_sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'edges'").fetchone()[0]
    if "near_copy" not in edges_sql:          # BE-15: the case pass saves new link kinds; rebuild to widen the CHECK
        create = re.search(r"CREATE TABLE IF NOT EXISTS edges \(.*?\n\);", SCHEMA, re.S).group(0)
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.executescript("BEGIN;\n" + create.replace("IF NOT EXISTS edges (", "edges_new (") + "\n"
                           "INSERT INTO edges_new SELECT id, case_id, source_id, target_id, kind, method, confidence, "
                           "history_id, created_at FROM edges;\nDROP TABLE edges;\nALTER TABLE edges_new RENAME TO edges;\nCOMMIT;")
        conn.executescript(SCHEMA)            # puts the edges triggers back
        conn.execute("PRAGMA foreign_keys = ON")
    if "deleted_at" not in {r["name"] for r in conn.execute("PRAGMA table_info(cases)")}:
        conn.execute("ALTER TABLE cases ADD COLUMN deleted_at TEXT")           # BU-15: deleted by hand
        conn.execute("ALTER TABLE cases ADD COLUMN deleted_by TEXT")
    for name in ("case", "evidence", "staging"):
        conn.execute("INSERT OR IGNORE INTO counters (name, value) VALUES (?, 0)", (name,))
    conn.close()


def next_number(conn, name):
    """Take the next number in a counter. Call inside a transaction so the ID and the record land together."""
    conn.execute("UPDATE counters SET value = value + 1 WHERE name = ?", (name,))
    return conn.execute("SELECT value FROM counters WHERE name = ?", (name,)).fetchone()[0]


class Tx:
    """BEGIN IMMEDIATE ... COMMIT, so ID assignment and the record it names are one step."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, *_):
        self.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        return False
