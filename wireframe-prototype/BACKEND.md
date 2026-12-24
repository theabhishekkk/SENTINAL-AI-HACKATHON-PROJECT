# Sentinel Vision backend (local build)

Built 22 Dec 2026 from the Backend Workflow board (P0 to P7; the board was rebuilt by phase, 1 to 6, the same day), the decided data model (P4-C3) and the
running-analysis rules (P4-C4). Screening runs the team's `sentinel_ai` plugin from the repo root.

Run it offline, as decided (Python, Flask + Jinja, SQLite, browser at 127.0.0.1:8765):

```bash
# from the repo root, once, with internet
pip install -r requirements-models.txt
python prepare_models.py
# then, offline
cd wireframe-prototype
python run_local.py
```

`SENTINEL_ENGINE=stub` runs without models and gives simulated results (`requirements-local.txt` is enough). The
hosted container uses it. The app never falls back to the stub by itself: if a real model can't load, images wait.

Data goes to `./data` (or `SENTINEL_DATA`): `sentinel.sqlite3`, originals in `evidence/<Case ID>/`, working
copies in `working/`, unconfirmed uploads in `staging/`. Tests: `python3 tests/test_backend.py`.

The screens are the same templates as the old demo (`templates/`, `static/`); `sentinel/web.py` feeds them real
data. From 22 Dec 2026 this backend was also served at https://sentinel.sarbananda.tech (offline when checked on 24 Dec), from an AWS server in
Mumbai (container from `Dockerfile`, managed with `backend_server.py`; see WIREFRAME-SYNC.md, "Live site"). Sample
images only online. The old Lambda demo (`app.py`) stays as a fallback.

## What each stage does

| Stage | Where | Built |
|---|---|---|
| P0 Case creation | `service.create_case`, `status`, `search`, `reopen` | Case ID assigned on Create case in the same transaction (Q11); title required, description optional (Q5); status worked out in the order Closed, New, Pending Analysis, Pending Review (P0-C2); loose Case ID search, a parent's ID finds its children (Q18); reopen to continue, or a child case that inherits evidence (Q4) |
| P1 Intake & validation | `service.stage_file` | Files are held in staging and checked: JPEG, PNG or WebP; up to 20 MB; up to 64 megapixels (above 24 the models use a smaller working copy); one still frame; readable. Duplicates are checked against the case and the same Upload page. Nothing is registered before confirm |
| P2 Evidence registration | `service.confirm` | On the one confirm (Q7, Q13): Evidence ID, SHA-256 of the original bytes, EXIF (no GPS or serial numbers) with warnings, read-only original, an image node in the evidence graph, and the Requested for link when Upload was opened from W09 (same case only) |
| P3 + P4 Screening | `screening.py` (abstract), `service.run_next` | One queue, one image at a time, in confirm order; pause after this image, resume next in line, cancel, start again (P4-C4). The stored file is re-checked against its SHA-256 first, then the working copy is made (orientation fixed, RGB, longest side 1,400 px). An error retries once, then the image fails and the queue moves on. The queue survives a restart. Each image records the engine settings it was screened with |
| P5 Outcome | `engine.decide` | The plugin's own rules (see The screening engine). For the stub, `outcome.decide`: 45/35/20 ensemble, 92/8 blend with the forensic signal; at or below 0.35 No Strong Signal, at or above 0.65 with agreement Flag for Review, otherwise Inconclusive; strength strong, moderate or weak (P4-C2) |
| P6 Decision & record | `service.decide`, `request_evidence`, `close` | Decisions are kept apart from the AI outcome and are append-only. Save decision is per image and never closes the case; a child case saves its own decisions on inherited images (BE-09). Finalise case (`close`) is its own action: No Further Action needs every image decided, and an image whose newest decision is Additional evidence requested still counts as undecided; Refer for examination can be chosen earlier (BU-01). Evidence requests store the reason, the items and who asked, and flag the case Awaiting Additional Evidence until evidence is confirmed or the case closes (BU-05) |
| P7 Reports | `service.report`, `image_report` | Case JSON report, and an image report for W08's Download JSON. The case report with every hash, observation, outcome, decision, request and the full history; the export is logged. The PDF is the browser's print of the report page |

Every action goes into the append-only case history. The database enforces these rules itself: history and
decisions can't be changed; edges are never overwritten and never cross cases; an Evidence ID never moves to
another case; Requested for stays inside one case.

## Built 23 Dec, to match the boards

- Cancel analysis (BU-16, UB-07) replaces Remove from queue: `cancel_analysis`, with the W07b confirm on W06 and W07.
  Waiting and paused images become Not analysed at once. An image being screened stops at its next stage: nothing
  from it is saved and its try doesn't count. `evidence.cancel_requested` keeps the request, so after a restart the
  image comes back Not analysed. Start analysis puts the images back.
- Outcomes are Title Case everywhere (BU-18): No Strong Signal, Inconclusive, Flag for Review. `db.init` upgrades an
  older database once and renames saved rows; case history keeps its wording. **Code from before 23 Dec can't save
  results in an upgraded database.**
- Workflow steps that can't be used yet are greyed out with the reason (UB-10, UX C0-I): `web.steps_off`.
- W10 of a Closed case says Reopen case to add evidence (UB-05). W02 shows the running analysis; W07 shows how many
  models are done; W08 of a Closed case shows who decided, when, and the note.
- A Closed case can't be closed again, analysed or given notes, and a deleted case can't be reopened, by the API either.

## The screening engine

`sentinel/plugin_engine.py` runs `sentinel_ai` and maps its result into an `Observation`. Its own rules
(`sentinel_ai/decision.py`) choose the outcome, so `outcome.py` applies only to the stub. Each check answers one question
against its own cutoffs and checks are never averaged; one signal is enough to flag. `details.checks` holds the answers.
See `docs/screening-checks.md`. Results saved by engine 0.1.0 (three views, weights, agreement) still open as they were. A model
that can't load puts the image back in the queue. An invalid score is retried once, then the image is Failed. An
image the plugin can't accept (under 128 px) is Failed at once with the reason. Tests: `python -m pytest tests` from
the repo root.

To use another engine, extend `ScreeningEngine` and pass it to `create_app(..., engine=...)` in `run_local.py`.

## Decided 22 Dec and built

- Evidence IDs are numbered per case (BE-11): stored as `CASE-001.EV-001`, always shown as `CASE-001 / EV-001`.
- A failed image (Q8, BU-02) keeps its cause and the stage it stopped at, with no outcome; Retry puts it back at
  the end of the queue. It can still be decided, and reports show the cause.
- Who (BU-03): every history entry, decision and evidence request records one setting, `SENTINEL_INVESTIGATOR`
  (default Demo Investigator). Sign-in or a name prompt is still open.
- A failed confirm (BU-06) keeps nothing: no records, no original files; the files stay in the upload area and
  W05 says why. At app start, original files with no record are removed.
- Readiness check (BU-12, phase 2b): before each image the queue asks the engine whether its models are available.
  If not, nothing starts, images stay Queued, the screens and status bar say Waiting, and the worker checks again
  every 30 s. ScreeningUnavailable mid-image puts that image back first in line (its try doesn't count), not Failed.
- Self-test (BU-12): `engine.self_test()` runs a built-in test image through each model and the face detector at
  app start and when an analysis is about to start (Confirm, Start analysis, Resume, after waiting); later images get
  the quick `available()` check. Settings shows the last result.
- Deleting a case (BU-15, Q28): nothing is deleted automatically. `delete_case` removes a Closed case's images,
  results, decisions, requests, graph and files (refused while a live child case exists); the case row stays with
  deleted_at/deleted_by and its history keeps a last entry listing each Evidence ID and SHA-256.
- Integrity re-check (phase 3): before screening returns, the original and the working copy are hashed again
  (original changed: integrity failure; working copy changed: rerun on a fresh clone, at most 3 attempts, then
  "Cannot be screened"). BE-15's case pass and case result were rewound on 22 Dec: not in the code; links saved
  before then stay in the database and are never shown.
- Working copies (BE-12) are removed when a case closes, and at app start for any Closed case; the originals stay
  and the screens show them. A new screening makes a new copy.
- About N min left (Q23, BU-17) = images left × the average time of images already screened; none before the first.

## Choices made where the board is still open

- Originals are stored as files next to the SQLite file, not inside it.
- Not built yet: the cross-image check Step B (rules R1 to R6, proposed),
  graph edges other than image contains face, retention (Q28), temp-file cleanup beyond
  unconfirmed uploads older than 12 hours.

Each image's values are printed on the terminal when its screening ends (`sentinel/terminal.py`).

## The examination (forensic gaps board, 22 Dec)

Code: `sentinel/exam.py` (records and lists), `file_checks.py` (Pillow only), `pixel_checks.py` (needs numpy and
OpenCV; says "Not available" without them). Tests: `tests/test_gaps.py` in the repo root.

- File, pixel and checklist findings never change the screening outcome. "Nothing found" proves nothing, and the
  for and against lists are not added up.
- Case question (W02, W03), scene checklist and claimed source, second review, and same/different photo answers are
  saved in `exam_records`: append-only, newest counts, read-only once the case is closed.
- The second reviewer must have a different name from the investigator. There is no sign-in, so the name is typed.
- Images screened before this version are checked the first time they are opened (`file_checks`).
- Every close keeps the JSON report as a numbered version (`final_reports`) that is never changed.
- Every suitable face, up to 5 and largest first, gets the face-swap check on its own. The highest value counts.
- The identical file (same SHA-256) in another case is pointed out. No result or decision is carried over.
- Pixel cutoffs were set on 9 pictures with known changes. That is not an accuracy test.
- C2PA: only the presence of Content Credentials is read. The signature is not verified.

Accuracy test, offline, from the repo root, with a CSV of `path,group,ground_truth` (real or fake):
`python -m sentinel_ai.evaluate photos.csv --variants copies` also tests a messaging-style and a screenshot-style copy.
