# Wireframe sync

The hosted prototype follows the screens on the Excalidraw+ scene "UX Workflow"
(https://app.excalidraw.com/s/uFeGMN20cw/2kC0gMtuF7p), frames C0-C to C5-C.
Each check reads the canvas (read-only), compares these fingerprints and updates
the app for any frame that changed.

## Who writes the code (Sarbananda, 22 Dec 2026)

- The sync check is responsible for spotting changes on both canvases, the UX Workflow (front end) and the Backend
  Workflow (back end), and by default it writes the code for them.
- Code that the UX Workflow session (or a Backend session) has already written into this app, or code given
  explicitly on either canvas, is authoritative. The sync check reads and understands it, keeps it, and continues
  building whatever is still missing on top of it. It never reverts or rewrites that code.
- In practice: before editing, re-read each file fresh and note what changed since the last sync; make small
  targeted edits rather than rewriting files; then run both test suites, deploy if templates or static files
  changed, and say in the Sync log which parts came from another session and which the sync check added.

## Last synced baseline

- Read at: 2026-12-22T14:16Z (canvas last edited 2026-12-22T14:13:24Z)

| Frame | Elements | Text hash |
|---|---|---|
| C0-C | 609 | 2237f96b |
| C1-C | 512 | 44cb15b5 |
| C2-C | 579 | 99898120 |
| C3-C | 362 | 99833692 |
| C4-C | 44 | 5c0ea0af |
| C5-C | 65 | e8c0a3ac |

Also read by hand: frame "C0-F · Case entry · Delete a closed case" holds screen W02b; its name doesn't end in
" · Screens", so the snippet skips it. Add `|| /^C0-F/.test(e.name)` to the snippet's frame filter. Baseline: C0-F | 56 | 2da25e43 (last edited
12:38:40Z). (C0-G, the case result screen, was deleted on 22 Dec at 14:11Z.)

## Live site (since 22 Dec 2026, 12:55 IST)

- https://sentinel.sarbananda.tech runs the **real backend** (`sentinel/`, SQLite, stored originals, the screening
  queue) on an AWS server in Mumbai: EC2 `t3.small` `i-018a1d4011c57a2ca` (ARM t4g had no capacity), 20 GB
  encrypted disk, fixed IP. CloudFront `E1QF7NLWATYS33` keeps the address and HTTPS certificate and is the only
  thing allowed to reach the server (port 80 from CloudFront's address list; no SSH, admin via Systems Manager).
- Data lives on the server at `/srv/sentinel/data`. Daily disk snapshots at 03:00 IST, kept 3 days. Alarms reboot
  or recover the server if its health checks fail; the container restarts itself.
- Banner: "Online build · sample images only · screening engine: stub (simulated results)".
- Everything is driven by `python3 backend_server.py <setup|deploy|point|rollback|protect|status|check>`:
  `deploy` ships the current code, builds it on the server, runs `tests/test_backend.py` inside the new image and
  only then swaps the container (a few seconds); `check` tests the live site without writing anything.
- The old demo (dummy backend on Lambda, `app.py`, `./deploy.sh`) stays as a fallback:
  `python3 backend_server.py rollback` sends the address back to it, `point` returns it to the server.
- Cost: about $0.72 a day (t3.small, disk, IP) from the AWS credits.

## After a code change (sync check)

1. Local: `PYTHONPATH=build/deps python3 tests/test_backend.py` and `PYTHONPATH=build/deps python3 smoke_test.py`
   (the demo shares the templates).
2. Live: `python3 backend_server.py deploy`, then `python3 backend_server.py check`.
3. Keep the fallback current: `./deploy.sh` (the Lambda demo; not what the address serves).

## How a check reads the canvas (read-only, Claude in Chrome)

Open the scene, wait for it to load, then run this in the page. It never changes the canvas.

```js
const start = document.querySelector('canvas.interactive') || document.querySelector('.excalidraw');
const key = Object.keys(start).find(k => k.startsWith('__reactFiber$'));
let f = start[key], api = null;
while (f && !api) { if (f.stateNode?.api?.getSceneElements) api = f.stateNode.api; f = f.return; }
const els = api.getSceneElements();
const h = (s) => { let x = 2166136261; for (let i = 0; i < s.length; i++) { x ^= s.charCodeAt(i); x = Math.imul(x, 16777619) >>> 0; } return x.toString(16).padStart(8, '0'); };
const out = {};
for (const fr of els.filter(e => e.type === 'frame' && / · Screens$/.test(e.name))) {
  const inside = els.filter(e => e.frameId === fr.id);
  const sig = inside.filter(e => e.type === 'text').map(e => `${Math.round(e.y - fr.y)},${Math.round(e.x - fr.x)}:${e.text}`).sort().join('|');
  out[fr.name.split(' · ')[0]] = {elements: inside.length, textHash: h(sig)};
}
out
```

A frame whose text hash differs from the table above has changed: dump its text elements (sorted by y, then x,
relative to the frame) and update the matching screen. Only the text hash matters; element counts can move with
cosmetic edits.

## Screen to file map

| Screen | Template |
|---|---|
| W01, W03 (over W01) | templates/w01.html, templates/_new_case_modal.html |
| W01a, W03 (over W01a) | templates/w01a.html |
| W02, W02a, W04 | templates/w02.html |
| W05 (states 1 to 5), W05a | templates/w05.html, static/upload.js |
| W06, W07 (queued, paused), W07a | templates/w06.html, templates/_analysis_panel.html, templates/_macros.html |
| W08 | templates/w08.html |
| W09 | templates/w09.html |
| W10 | templates/w10.html, templates/_report_body.html |
| Dummy backend | app.py, store.py |

## Backend Workflow board (since 22 Dec 2026; rebuilt 22 Dec, 12:00 IST)

Scene: https://app.excalidraw.com/s/uFeGMN20cw/3OaJapr1ucx. Its changes go into the local backend (`sentinel/`, see
BACKEND.md). On 22 Dec around 12:00 IST the board was rebuilt: the P0 to P7 frames were deleted and replaced by one
frame per phase of the investigator's flow, each with three lanes (Investigator · screens, Backend · server and
database, Screening engine · abstract), plus Case status, What is stored, and Open questions. Grey boxes and grey
text (#868e96) are Proposed; black is decided.

Fingerprint: group frames by the part of the name before the first " · " (`1` to `6`, `Case status`,
`What is stored`, `Open questions on this flow`) and hash the sorted `y,x:text` lines of each group. Also keep a
wording-only hash (sorted texts, no positions) so a moved frame can be told apart from a reworded one.

```js
const out = {};
for (const fr of els.filter(e => e.type === 'frame')) {
  const t = els.filter(e => e.frameId === fr.id && e.type === 'text');
  out[fr.name.split(' · ')[0]] = {
    hash: h(t.map(e => `${Math.round(e.y - fr.y)},${Math.round(e.x - fr.x)}:${e.text}`).sort().join('|')),
    wording: h(t.map(e => e.text).sort().join('|'))};
}
out
```

Baseline, read 2026-12-22T14:17Z (board last edited 2026-12-22T14:11:04Z):

| Frame | Texts | Hash | Wording | Backend code |
|---|---|---|---|---|
| 1 · Case entry | 48 | dac9e04b | 4c732a90 | service.create_case, status, search, reopen; web.case_view, settings |
| 2 · Upload evidence | 29 | 1ed58caf | 9c4b085d |
| 2b · Readiness check | 16 | ad1b81a6 | 47384ce5 | service.models_ready, waiting_for_models, run_next; screening.ScreeningEngine.available | service.stage_file, discard_staged, confirm |
| 3 · Analysis | 47 | e33edd2f | b88cf042 | service queue (pause, resume, remove, start, run_next), screening.py (abstract) |
| 4 · Review results | 10 | 1b7bcd91 | a30dd2b8 | web.w08, ev_view; outcome.py |
| 5 · Decision | 29 | 584e87e2 | 7bbd3e1c | service.decide, request_evidence, close |
| 6 · Reports & what next | 25 | ae3f87c5 | 9f463d31 | service.report, image_report, note_report, clean_staging |
| Case status | 14 | 9e68ccba | 4fe18787 | service.status |
| What is stored | 6 | 17acd93e | 4c0d8f48 | db.py schema, files under data/ |
| Open questions on this flow | 4 | 27e86e85 | c916dce4 | (open questions only) |
| Task board | 189 | 1691e8ed | 0ecbf3ac |
| Data model | 56 | 9e486b2b | c1d68702 | db.py schema and triggers, files under data/ (drawn from the code, BE-03; compare, never edit the board) | (audit tasks: build only what a card marks decided or moves to Done) |

After a backend change: follow "After a code change" above. The live site runs this backend, so every change in
`sentinel/`, `templates/` or `static/` is deployed with `backend_server.py deploy`.

## Sync log

- 2026-12-21 23:12 IST: first build matched to all six Screens frames (baseline above). Gaps the canvas leaves open
  were filled with working placeholders: W08's Finalise case asks for an outcome (No Further Action or Refer for
  examination) and closes the case once every image is decided; W02's Record final decision opens a form on W10;
  W09's Re-run full analysis is replaced by Add evidence through Upload (Q10); Settings is a plain page.
- 2026-12-21 23:25 IST: C1-C, C2-C and C3-C changed. The team dropped "batch" wording: W05 says "confirm them all
  straight away" and "These images start when it finishes"; W06 shows "3 images · Analysis started" and "Images being
  analysed (locked while analysis runs)"; the W07 queued note says "These images start automatically" and "Only one
  image is analysed at a time". W08: "< Case dashboard" replaces "< Batch overview", "image 2 of N in this case",
  "Add more images" replaces "Analyse another batch", and the Recent batches sidebar list is gone. Deployed; local and
  live tests pass.
- 2026-12-22 00:08 IST: C5-C changed only in W10's navigation notes ("Start a new case → W03", "Exit → W01"). The
  hosted W10 already opens the new case form over W01 and exits to W01, so no code change or redeploy.
- 2026-12-22 01:00 IST: the local backend was built from the Backend Workflow board (BACKEND.md). Board baseline
  recorded. Its 00:39 edit marked P2-C Requested for and P6-C Evidence request as decided; both were already
  built, and Requested for is now held to the same case by the backend and the database. Also fixed in the shared
  templates: hidden buttons stayed visible on W05, and the empty W01 list now says "No cases yet". Demo redeployed.
- 2026-12-22 IST (Claude, canvas session): Sarbananda asked for the sidebar "←  All cases" and W01's "View all cases (N)  →"
  to be buttons, not links. Canvas: both are outlined buttons (all 20 case sidebars; W01 and the W01 behind W03).
  Prototype: `templates/base.html` and `templates/w01.html` now use the `button` class; `.side-back` in
  `static/app.css` keeps only `margin-top: auto`; `.view-all` spans the full width of the case list, like the case rows, as on the canvas. An "Exit case" button (to W01, `data-leaves-case`) now sits under "←  All cases" in every case sidebar, as on the canvas. W01 hides "Use an existing case" until at least one case exists; with none, the Create card fills the content area (`.entry-grid.single`), the Menu hides All cases and `/cases` redirects to W01 (`has_cases` in both apps' context processors). Local smoke test and `tests/test_backend.py` pass. Not deployed yet.
  The canvas has other changes since the last baseline (W09 cleanup, Upload opened from W09 with its preview, W08
  compared state, W05a full size, re-grid to 8424-tall Screens frames); this entry does not sync those.
- 2026-12-22 01:10 IST: all six Screens frames changed; the Backend board did not. Every case screen's sidebar
  gained "Exit case" under "← All cases" (the UX Workflow session had already added it to base.html and app.css;
  left as it made it). New W05 state opened from W09: a banner with the request (image, when, what was asked for,
  why) and a preview that shows each new file next to the requested image, with "earlier | new" file details and
  zoom moving both. New W08 state for an image added for a request: "added for the EV-006 request" and a
  "Compared with" panel (outcome, combined score, models agree; image quality shows "Not measured yet" because P3
  quality isn't built) above the diagnostics. W09 wording updated. Both the demo and the local backend support it;
  the demo now records Requested for too. Tests pass locally and live; deployed.
- 2026-12-22 IST (Claude, canvas session): UX-11. The canvas now has "W01b · Settings (read-only)" at the bottom of C0-C:
  This device (data folder, SQLite, cases, evidence images, storage used, 127.0.0.1:8765 offline), Screening models
  (three models, pinned version, available offline, 0.45/0.35/0.20) and About (version, runs on this device, results
  support judgement). Synced the same day: templates/settings.html follows W01b, and every value is read from the
  running app (local: data folder, SQLite file, case and evidence counts, storage used, host, engine name and
  version; hosted: DynamoDB state, counts, host). No model version is claimed, because MODELS pins none. With the stub
  engine the models show as "Not loaded", and the status bar now says "Models: simulated (stub engine)" instead of
  "Models: available". The hosted demo says "Models: simulated in this demo · Analysis runs on the demo server" (UX Q24
  is still open for the real app's wording) and keeps "Reset sample data" in a "Demo only" panel. Tests pass; not deployed.
- 2026-12-22 IST (Claude, canvas session): Backend Workflow board, groups P0 and P3 changed (fingerprints will differ).
  P0-C: device summary for Settings (counts, database file, storage; read-only, nothing stored). P3-C: engine and
  model status (name, version, loaded or not; Settings and the status bar show exactly that; nothing new stored).
  P3-E: new open question Q30 (pin and record each model's revision). The local backend already does the first two
  (sentinel/web.py settings() and models_label()); Q30 needs no code until it is decided.
- 2026-12-22 IST (Claude, canvas session): UX-06. W10's status badge reads "Closed" instead of "Decided" (C5-C), because
  "Decided" is not one of the four case statuses. Prototype: templates/w10.html shows chip "Closed" for a closed case;
  smoke_test.py's W10 check now expects "Closed" (step renamed "W10 closed"). Local tests pass; not deployed.
- 2026-12-22 IST (Claude, canvas session): UX-13, UX-14, UX-15 and a header change. Canvas: "Local workbench ·
  Investigator" removed from every wireframe header (29); the W01 behind W03 says "with a title and an optional
  description"; W02a's statement reads "I confirm I am reopening CASE-002 on purpose and understand this is recorded
  in its case history with my name and the time." (confirmed by Sarbananda, 22 Dec); row B chips name the C0 entries and C5-B ends
  in a "Continues in C0" chip instead of End. Prototype: the header span is gone from templates/base.html, the W02a
  statement in templates/w02.html matches (with the real Case ID), and smoke_test.py no longer expects "Local
  workbench" on W01. Tests pass; not deployed.
- 2026-12-22 01:35 IST: no code from this check. The UX Workflow session is building the 22 Dec canvas changes in
  these same files (app.py, sentinel/web.py, settings.html, w01.html, w10.html, edited 01:12 to 01:29), so this
  check left them alone to avoid overwriting its work. Already in by that session: W01b read-only Settings, the
  W10 chip "Closed", W01's first-use text, and the two Backend board decisions (P0-C Settings device summary,
  P3-C engine and model status: "Models: simulated" with the stub). Not in yet: W01 search results label with ×,
  W01 no match with Clear search, W01 first use without All cases in the Menu, W01a empty-filter state with Show all
  cases, W01a search with no match. C0-C keeps its old baseline so the next check looks again. C5-C, P0 and P3
  baselines updated. Both test suites pass on the files as they stand; not redeployed (the shared files are mid-edit).
- 2026-12-22 01:55 IST: ownership rule set by Sarbananda (see "Who writes the code"). Finished C0-C on top of the
  UX Workflow session's work. From that session, kept as written: W01 first use (only Create a new case, no All
  cases in the Menu via has_cases), W01b read-only Settings in both backends, the engine-based "Models: …" status,
  W10's Closed chip. Added by this check: W01 search results ("Results for “2” · 2 cases", × to clear, results
  update as you type) and the no-match state with Clear search; W01a × to clear, search as you type, the
  empty-filter state ("No Closed cases", why, Show all cases) and the no-match state, which names the filter too.
  Both test suites pass; deployed; live test passes and search as you type was checked in Chrome.
- 2026-12-22 02:25 IST (not from a canvas change; Sarbananda asked for the app's identity): new logo (a diamond with
  an eye, mint on navy) in static/brand/, made by branding/make_icons.py: favicon.ico and logo.svg for tabs, app
  icons 180/192/512 plus a maskable one, and a 1200x630 link-preview image. Tab titles now lead with the name
  ("Sentinel Vision · All cases"). An install manifest names the app "Sentinel Vision", so installed it shows with
  that name and icon in the taskbar; an "Install app" button appears in the header when the browser offers it.
  Link previews (Open Graph, Twitter) use sentinel.sarbananda.tech. Branded 404 page. Both apps serve /favicon.ico
  and /manifest.webmanifest. Tests pass; deployed; checked in Chrome (installable, button shown).
- 2026-12-22 02:40 IST: UX canvas: "Local workbench · Investigator" was removed from every header and W02a's
  statement now reads "I confirm I am reopening CASE-002 on purpose…"; the UX Workflow session had already made
  both changes in the app, so no code from this check. Backend board: a new row F on every stage maps each screen
  action to its backend step (Built, Decided, Proposed, Open), plus "UX:" labels. Added by this check for the
  Decided rows: counts and status from the case's own evidence only, so a new child case starts New (P0-C2, P0-F);
  the reopen log records the typed Case ID and the statement, in both cases (P0-F); case history shows who
  (P0-F); Settings shows one status line per model (P3-F); W09's Add evidence saves the request before opening
  Upload (P6-F); W08's Finalise case records the case's final decision and closes it (P6-F; whether every image
  must be reviewed first stays open, UB-01/02, and isn't enforced); W08 Download JSON gives that image's report
  (P7-F). Demo backend updated the same way. Proposed rows left as they are (working copy and EXIF at screening
  time, View results opening the first screened image, a temp folder emptied at start). Tests pass; deployed.
- 2026-12-22 03:05 IST: UX canvas unchanged. Backend board rearranged, not reworded: P0-C2 and P4-C2 to P4-C4 moved
  to a band at the bottom of the board and four pointer notes say so (Pipeline overview, P0-C, P0-E, P4-C); row F
  frames moved too. No rule changed and nothing was deleted, so no code was needed. Overview, P0 and P4 baselines
  updated.
- 2026-12-22 12:05 IST: sync checker restarted (job 212d01b7). UX canvas unchanged. Backend board rebuilt by another
  session: all P0 to P7 frames deleted, replaced by six phase frames (1 Case entry to 6 Reports) with lanes for the
  screens, the backend and the abstract screening engine, plus Case status, What is stored and Open questions. It
  restates what is already built. Added by this check for its two decided (black) items that weren't built:
  working copies are now made when an image is screened (Preprocess), not at confirm, and the image endpoint shows
  the original until then; downloading the PDF report now logs "report exported" like the JSON one. Left as
  Proposed (grey): removing temporary files and working copies after analysis, one temporary folder per upload.
  New baseline taken per phase frame. Both test suites pass; backend only, so no redeploy.
- 2026-12-22 12:25 IST: UX canvas C0-C: W01b Settings says "Combined 0.45 / 0.35 / 0.20 into one score" (marker
  dropped); the app's Settings (written by the UX Workflow session) didn't have that line, so this check added it
  under the model list, built from the model weights; W03's "Derived metadata" texts were only re-saved. Backend
  board: phase frames unchanged; a new "Task board · Closed-loop audit" frame lists 33 backend audit tasks, all To
  do, none decided, so no backend code. The local build already answers some of them: BE-01 (abstract screening
  interface, sentinel/screening.py), BE-02 (a mid-screening image goes back to the queue on restart), BE-04 (a
  Closed case refuses new evidence), BU-09 (Start analysis for removed images), BU-11 (case history, newest first,
  with who). Tests pass; deployed; live test passes.
- 2026-12-22 12:58 IST: the real backend went live at sentinel.sarbananda.tech (Sarbananda: "same existing live link
  ... no extra management"). Container (Dockerfile; gunicorn, one process, runs as a regular user so stored
  originals really are read-only), EC2 t3.small in Mumbai behind the existing CloudFront address, daily snapshots,
  recovery alarms, Settings wording for the server (HOSTED_ON), uploads refused when under 1 GB of disk is free.
  The backend tests pass inside the image on the server; the live check passes. The Lambda demo stays as fallback.
- 2026-12-22 13:16 IST: UX canvas unchanged. Backend board: another session marked 11 task cards Done and rewrote
  phases 1 to 5, What is stored and Open questions to match. 10 of them were already built in sentinel/ (BE-04
  closed case refused, BE-05 staging cleaned after 12 hours, BE-06 progress feed every 1.2 s, BE-08 final decision
  cleared on reopen, BE-10 newest decision counts, BU-08 actions by status, BU-09 Start analysis, BU-11 case
  history, BU-14 duplicate check by SHA-256, BU-19 W08 order). Added by this check for BE-02 (restart): an image
  left mid-screening goes back first in line without using up its one retry, the case history records the
  restart, and working copies are written to a temporary file and moved into place so nothing half-saved is
  reused. Tests pass; deployed to the live server; live check passes. Note: the board now holds links with query
  data, so read it in small, link-stripped pieces.
- 2026-12-22 15:30 IST: both boards changed (UX edited to 09:43Z: W07 failed image, W08 per-image decision,
  Finalise case, failed and inherited image states, W01a Awaiting filter; Backend edited to 09:33Z: the 22 Dec
  decisions BE-09, BE-11, BU-01, BU-02, BU-04, BU-05, BU-13, BU-17). Built in sentinel/ and app.py:
  Evidence IDs numbered per case (stored key CASE-001.EV-001, always shown as CASE-001 / EV-001; older keys
  still work); a failed image keeps its cause and where it stopped, with no outcome, and W07/W08 offer Retry
  (back to the end of the queue); Save decision never closes the case; W08 Finalise case dialog, where No
  Further Action is refused while any image has no decision and Refer for examination leaves them as Not
  reviewed before referral in the reports; a child case saves its own decisions on inherited images and shows
  the parent's; Additional evidence requested replaces Needs more evidence everywhere; saving a request flags
  the case Awaiting Additional Evidence (W02 Needs evidence, W01a filter), cleared on confirm or close; new
  images confirmed while the case is paused join the queue paused; about N min left comes from the average time
  of images already screened (none before the first finishes). Kept CASE-001 Case IDs (the boards' C-0001 is an
  example). Not built: the grey proposals (newest Additional evidence requested not counting as decided; child
  creation logged in both cases) and open UB-07 cancelling. 10 backend tests and the demo smoke test pass;
  deployed 20261222-152531; live check passes.
- 2026-12-22 15:50 IST: both boards changed again (UX to 09:44Z: W02a child-case wording, W09 header and status
  bar, W10 report headings and a note on undecided and failed images; Backend to 10:00Z: the grey proposal is
  now decided, so an image whose newest decision is Additional evidence requested counts as undecided; W08
  opens on the first undecided image and the Finalise case dialog lists the undecided images; referred-case
  reports say Additional evidence requested for images waiting for evidence). No code from another session
  (only BACKEND.md, this check's own, was newer). This check added: the undecided rule in sentinel/ and app.py
  (No Further Action refused with the images named; W08 count and default image), the list in the Finalise
  case dialog, the W09 status bar ("Status: Additional evidence requested" while nothing runs), the W02a and W10
  wording, and report headings "2. Evidence IDs (CASE-001 / EV-001) and hashes" and "3. Findings and the
  decision on each image". 10 backend tests and the demo smoke test pass; deployed 20261222-154631; live check
  passes; Lambda fallback redeployed.
- 2026-12-22 16:15 IST: UX Screens unchanged. Backend board changed to 10:41Z: phase 3's Queue box and task BE-07
  say images confirmed into a paused case are queued and start in their turn, and only the images that were
  paused wait for Resume (the 15:30 check had built the opposite from the earlier wording); What is stored links to
  a new Data model frame (BE-03, drawn from sentinel/db.py), and several Task board cards moved to Done as built.
  No code from another session. This check corrected sentinel/service.confirm and its test (the demo backend
  already queued them) and compared the Data model frame with the live schema: every table, field, foreign key,
  trigger, WAL and file path matches, so no schema change. 10 backend tests and the demo smoke test pass;
  deployed 20261222-161459; live check passes; Lambda fallback redeployed.
- 2026-12-22 16:45 IST: UX Screens unchanged. Backend board changed to 11:10Z: BE-12 decided (phase 6, What is
  stored, Data model): working copies are removed when a case closes and, at app start, any left from Closed
  cases; originals stay and screens show them. Phase 5 now says an inherited image in a child case needs the
  child's own decision (already built). The rest were drawn routes (phases 1, 2, 3, 5: BE-13, BE-14) and Task
  board cards moved to Done. No code from another session. This check added Backend.remove_working_copies (on
  close) and clean_closed_working_copies (at start) with tests; the image route already falls back to the
  original, and the demo backend keeps no files. 10 backend tests and the demo smoke test pass; deployed
  20261222-164444; live check passes; Lambda fallback redeployed.
- 2026-12-22 17:15 IST: both boards changed. UX (to 11:30Z): W05 has a new "saving failed (nothing was saved)"
  state; W01b Settings has an Investigator row (Demo Investigator, placeholder) and a new About line; W02's final
  decision line names who recorded it. Backend (to 11:32Z): BU-03 decided (one setting, Demo Investigator for now,
  recorded as who everywhere; real identity still open) and BU-06 drawn for this check (phase 2 "Saving fails":
  nothing from a failed confirm is kept, the files stay in the upload area and W05 says why; at app start,
  originals with no record are removed); What is stored, Data model and Open questions say the same. No code from
  another session. This check added: ACTOR from one setting (SENTINEL_INVESTIGATOR, default Demo Investigator),
  the Settings row and About line in both backends, W02's "· Demo Investigator"; confirm checks free space first,
  removes any original it wrote when anything fails, deletes upload-area files only after the commit, and returns
  "Nothing was saved: ... try Confirm again"; W05 shows it on the page with "Not saved · your N images are still
  here"; orphan originals are removed at start. 11 backend tests (new: failed confirm) and the demo smoke test
  pass; deployed 20261222-171631; live check passes; Lambda fallback redeployed.
- 2026-12-22 17:45 IST: both boards changed. UX (to 11:51Z): W07 has a new "waiting for the screening models"
  state; W02 has a Needs evidence strip with "Add evidence for EV-x". Backend (to 12:13Z): BU-12 decided, with
  a new frame 2b · Readiness check (between Upload and Analysis: models loaded and answering, at start and
  before each image; if not, nothing starts, images stay Queued, W06/W07 and the status bar say Waiting,
  checked again every 30 s; models stopping mid-image put that image back first in line, not Failed); BU-10
  decided (W02 lists each open request, own images whose newest decision is Additional evidence requested, with
  its own Add evidence that opens Upload with the request). No code from another session. This check added
  Backend.models_ready / waiting_for_models, the readiness check in run_next and a 30 s worker wait,
  _back_first_in_line for ScreeningUnavailable, the W06/W07 Waiting state, the status bar ("Status: Waiting ·
  Models: not available · checking every 30 s") and the W02 strip; tests for both. 12 backend tests and the demo
  smoke test pass; deployed 20261222-174553; live check passes; Lambda fallback redeployed. The stub engine is
  always available, so the live site doesn't show Waiting.
- 2026-12-22 18:20 IST: both boards changed. UX (to 12:38Z): W02 of a Closed case has Delete case; a new frame
  C0-F draws W02b (confirmation: statement, type the Case ID; refused with a reason while a child case exists;
  then W01, where searching the Case ID says when and by whom it was deleted); W01b shows the last self-test.
  Backend (to 12:39Z): BU-15 decided (Q28: nothing deleted automatically; a Closed case with no child case is
  deleted by hand; images, results, decisions, requests, graph and files go; the case row stays marked Deleted
  with deleted_at/deleted_by; history stays with a last entry listing each Evidence ID and SHA-256); BU-12
  refined into a self-test (a built-in test image through each model and the face detector at app start and
  whenever an analysis is about to start; a quick loaded-check before later images; the failed part is named).
  No code from another session. This check added: engine.self_test() (stub passes while available),
  Backend.run_self_test/analysis_starting and the self-test in run_next, the failed part on the status bar and
  W07, the Settings line; db columns deleted_at/deleted_by (migrated), Backend.delete_case/deleted_matches,
  search and children skipping deleted cases, W02 Delete case and the W02b dialog, the W01/W01a deleted note and
  POST /api/cases/<id>/delete in both backends. 13 backend tests (new: deletion) and the demo smoke test pass;
  deployed 20261222-181814; live check passes; Lambda fallback redeployed.
- 2026-12-22 18:45 IST: UX Screens unchanged (C0-F, W02b, also unchanged; its baseline recorded). Backend board
  changed to 13:08Z, in phase 3 only: two labels linking the screening box to the Screening Pipelines and AI
  Tasks canvas. A cross-reference, no rule: no code needed, nothing deployed.
- 2026-12-22 19:20 IST: both boards changed. UX (to 13:43Z): W02's note points to a new frame C0-G, "W02 · state:
  analysis finished, with the case result" (also on W07): the images grouped by suggested next step (Needs the
  lab, Better evidence, No strong signal, Failed) plus what was found across images; a suggestion only. Backend (to
  13:41Z): BE-15 decided ("Analysis covers the whole case"): our rules turn scores into the outcome (already so:
  outcome.decide; the engine returns no outcome of its own); a case pass after each saved image saves suggested
  links (copy, near copy, face or background from, same device, taken before, conflicts with; method and score;
  never changes an outcome); the case result is worked out each time, not stored; and, before Screening returns,
  the original and the working copy are hashed again (original changed: integrity failure; working copy changed:
  rerun on a fresh clone, 3 attempts, then "Cannot be screened"). Grey proposal not built: outcomes recording the
  rules version. No code from another session. This check added: the integrity re-check with 3 attempts in
  run_next; Backend.case_pass (pixel SHA-256 copies, dHash near copies, face-crop dHash when the engine gives a face
  box, EXIF device, capture-time order and clashes; background needs the real engine's segmentation, not looked
  for), case_links and a start-up backfill that saves only new links; the edges CHECK widened (table rebuilt in
  place, triggers restored, rows kept); the case result panel on W02 and on W07 when done, in both backends. 15
  backend tests (new: integrity, case pass) and the demo smoke test pass; deployed 20261222-191907; live check
  passes; Lambda fallback redeployed.
- 2026-12-22 19:45 IST: both boards rewound BE-15. UX (14:11Z): the C0-G frame (case result screen), its W02 note
  and the C2-B "W07 and W02 show the case result" box were deleted. Backend (14:11Z): the BE-15 card and its phase
  3 and Data model texts were removed, and phase 3 now says, decided: "BE-15 rewound at Sarbananda's request: there
  is no case pass and no case result. Remove from the code ... Keep outcome.decide and the integrity re-check".
  This check removed its own 19:20 code as told: Backend.case_pass, case_links, the start-up backfill, the case
  result panel and macro on W02 and W07 in both backends, their CSS and the case-pass test (replaced by a test that
  none of it runs or shows). Kept: the integrity re-check with 3 attempts, the widened edges CHECK, and any links
  already saved (never shown). 15 backend tests and the demo smoke test pass; deployed 20261222-194457; live check
  passes; Lambda fallback redeployed.
