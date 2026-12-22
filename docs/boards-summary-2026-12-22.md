# Sentinel Vision: everything on the Main boards

Read from the 12 Excalidraw scenes in **Main** on 22 Dec 2026. This is a condensed reference, not a verbatim copy. Statuses are what the boards say; the code was not checked.

## 1. The project

- **Product:** Sentinel Vision, an offline image-evidence triage tool for district cyber-cell investigators.
- **Team:** Code Catalyst. **Finale:** 22-23 Dec 2026, Amity University, Noida.
- **Problem:** forwarded photos lose metadata and quality, so real/fake detectors mislead. A false alarm can discredit a genuine complainant.
- **Principle:** the system screens; the investigator decides.
- **Outcomes:** No strong signal, Inconclusive, Flag for review. A technical failure is not an outcome.
- **Investigator decisions:** No Further Action, Refer for examination, Additional evidence requested.
- **Not doing:** "verified authentic" verdicts, naming the generator tool, training own models, using real case data, sending evidence to external services.

## 2. The scenes

| Scene | Purpose | Frames |
|---|---|---|
| Sentinel Vision PRD | Scope, requirements, acceptance checks, risks | 9 |
| UX Workflow | Screens W01-W10, flows, UX task board, questions | 31 |
| Backend Workflow | Six-phase flowchart, data model, backend task board | 12 |
| Screening Workflow | 12-stage pipeline, evidence graph, plugin sandbox tests, roadmap | 27 |
| Screening Pipelines and AI Tasks | Data flow of one screening, AI tasks and their safety checks | 9 |
| AI screening workflow | Plain-language AI explanation, 12-stage investigator SOP | 10 |
| Task Management | T-01 and the 7-phase build/test/validate plan | 13 |
| Forensic Image Verification Gaps | 38-check forensic checklist against the app | 8 |
| Market Analysis and Build Plan | Competitors, market, five finale builds, pitch | 13 |
| Hosting & Presentation Findings | Online/offline hosting, demo setup, timetable | 6 |
| Workflow Issues & Team Notes | 14 workflow issues, ID rules, plain-language guide | 0 |
| Presentation showcase | Excalidraw's stock template; no project content | 8 |

## 3. App workflow (Backend and UX)

1. **Case entry (W01-W04).** Create a case (title required, description optional) or find one by ID/title. Case ID is assigned on Create case. A Closed case is reopened (W02a) by ticking a statement and typing its ID, either continuing it or starting a linked child case.
2. **Upload (W05).** One or many JPEG/PNG/WebP files, up to 20 MB and 24 MP, one frame, no duplicates (SHA-256). One confirm assigns Evidence IDs and hashes. If saving fails, nothing is kept.
   - **2b. Readiness self-test.** A built-in image goes through all three models and the face detector. On failure images stay Queued and it retries every 30 s.
3. **Analysis (W06, W07).** One image at a time, with pause, resume, remove and retry. Progress refreshes every 1.2 s. After a restart, interrupted images go first in line.
4. **Review (W08).** Outcome, scores and diagnostics beside the original.
5. **Decision (W08, W09).** Decisions are append-only. No Further Action is refused while any image is undecided; Refer for examination is allowed earlier. The final decision closes the case.
6. **Reports (W10).** Case report as PDF and JSON; single image as JSON only. A Closed case with no child case can be deleted by hand (W02b); its history stays.

**Case statuses:** New, Pending Analysis, Pending Review, Closed. Queued and Paused are labels. Awaiting Additional Evidence is a flag.

**Storage:** SQLite tables `cases`, `evidence`, `staging`, `counters`, `observations`, `plots`, `outcomes`, `decisions`, `evidence_requests`, `history`, `nodes`, `edges`. Originals are read-only. Working copies are removed when the case closes; staged files after 12 hours.

**ID format:** stored as `CASE-001.EV-001`, numbered per case.

## 4. Screening pipeline (latest plugin design)

Stages: 01 reception, 02 readiness, 03 integrity, 04 metadata, 05 preprocessing, 06 quality, 07 face detection, 08 AI models, 09 forensic diagnostics, 10 fusion, 11 decision gates, 12 result and storage.

| Setting | Value |
|---|---|
| Models | SwinV2 40%, CommFor Frontier 35%, SigLIP2 25% |
| Normal views | Full 50%, face 30%, mirrored 20% |
| Small face (under 8% of image), SigLIP2 only | Face 70%, mirrored face 20%, full 10% |
| Final score | 92% AI + 8% regional ELA; AI alone if ELA is unavailable |
| Disagreement | Highest minus lowest score of 0.30 or more gives Inconclusive |
| Cutoffs | Below 0.40 no strong signal; 0.40 up to 0.75 Inconclusive; 0.75 or above flag |
| Face | At least 64 x 64 px, 15% margin; no face gives Inconclusive |

- **Gates, in order:** complete, suitable, models agree, cutoffs.
- FFT, blur residual and metadata are shown but never scored.
- **Final integrity check:** if a working copy changed, rerun from a fresh clone, three attempts in all, then "Cannot be screened". If the original changed, stop.
- All weights and thresholds were set by hand and are provisional.

### Sandbox test results

| Image | Truth | Plugin | Flask app |
|---|---|---|---|
| test_face.jpg | Real | No strong signal, 5.9 | Inconclusive, 46.2 |
| Same, recompressed Q45 | Real | No strong signal, 5.6 | Inconclusive, 35.1 |
| test_fake.jpeg | Fake | Flag for review, 85.7 | Flag for review, 74.6 |
| Crop, face 4% | Real | No strong signal, 7.0 | Inconclusive, 47.8 |
| Crop, face 9% | Real | Inconclusive, 22.9 | Inconclusive, 48.1 |
| Crop, face 13% | Real | Inconclusive, 17.8 | Inconclusive, 40.9 |
| Crop, face 25% | Real | Inconclusive, 14.1 | Inconclusive, 52.3 |

Six of the seven are versions of one photo, so this says nothing about accuracy. SigLIP2 scored the full real photo 1.00 fake.

- **Fixed in the sandbox:** very large image crash, lost capture time, invalid (NaN) score accepted.
- **Still open:** transparent images, relative model paths, unpinned model versions, SigLIP2's weight.

### Evidence graph (longer-term design)

Images, faces and regions become nodes; links such as same source, same device, taken before, derived from, same person and overlaps become edges. Four levels: 1 graph skeleton, 2 people and history, 3 scene geometry, 4 learned reasoning. The finale reaches Level 1 at most. The graph never lowers an image's own outcome.

## 5. Gaps and market

- **Forensic checklist:** of 38 checks, 3 done, 13 partly, 22 missing. The biggest gap is examining what the photo shows (light, shadow, perspective, hands).
- **11 extra PDF checks:** include XMP edit history, AI watermarks, CFA pattern, documents and screenshots, every face in a group.
- **What to add first:** guided scene checklist, file history check, warnings for unsuitable photos.
- **Competitors:** pi-authentify, Vastav AI, FakeCheck (C-DAC), DeepGaze, Amped Authenticate, Sensity AI, Reality Defender, Magnet Verify. Features come from vendor pages and news; none were tested.
- **Position:** first check at a district cyber cell before the forensic lab. The strength is the review workflow, not proven accuracy.
- **Five finale builds:** prove it on 50 labelled images, fix Inconclusive, forwarding check, stronger record, PDF report.
- **Do not claim:** first in India, only offline tool, more accurate than competitors, court-admissible, verified authentic.

## 6. Work status

- **Backend board (33 tasks):** 3 to do, 6 in progress, 24 done. To do: BE-01 screening interface, BU-16 cancel analysis, BU-18 outcome label wording.
- **UX board (32 tasks):** 7 to do, 3 in progress, 22 done.
- **Team board:** T-01 (Divya Nair), define what goes into and comes out of Screening. To do.

| Phase | Verified | Status |
|---|---|---|
| 1 Plugin audit | 0 of 17 | Ready to start |
| 2 Benchmark dataset | 9 of 15 | In progress |
| 3 Evaluation pipeline | 0 of 15 | Not started |
| 4 Test each model | 0 of 13 | Not started |
| 5 Tune the ensemble | 0 of 10 | Not started |
| 6 Final test | 0 of 10 | Not started |
| 7 Proposal check and demo | 1 of 25 | Not started |
| App integration lane | 0 of 14 | In progress |

The benchmark holds 240 images split 48 exploration, 48 validation and 144 sealed test. No benchmark results exist for any model.

**Roadmap if time is short:** offline demo, 50-photo test on both engines, then three guided questions.

## 7. Demo and timetable

- Runs at `127.0.0.1:8765` on a team laptop with Wi-Fi off; a second laptop is the backup.
- Stack: Python 3.12, Flask 3, Jinja, plain CSS/JS, SQLite, PyTorch, Transformers, OpenCV.
- Hosted test copy (proposed only): Hugging Face Docker Space, $9/month PRO, test images only.
- The hosting board says 2 of 3 model files had not finished downloading (noted 20 Dec, for the older models).

| Tue 22 Dec | | Wed 23 Dec | |
|---|---|---|---|
| 09:00 | Build starts | 08:30-10:30 | Mentor review 2 |
| 12:00-13:30 | One sample running end to end | 11:30-13:30 | Prototype testing |
| 14:30-16:30 | Test; prepare for review 1 | 14:30-16:30 | Verify presented data |
| 17:00-19:00 | Mentor review 1 | 17:00-20:30 | Rehearsal, final presentations, Q&A |
| 19:00-20:30 | Address feedback | 21:00-22:00 | Build ends; winners |

Times are tentative, IST.

## 8. Where the boards disagree

| Topic | One place says | Another says |
|---|---|---|
| Models | PRD, UX W01b, T-01: older models or 45/35/20 weights | Latest plugin: SwinV2, CommFor, SigLIP2 at 40/35/25 |
| Cutoffs | PRD and Flask app: 0.35 / 0.65 | Plugin: 0.40 / 0.75 |
| Finale engine | Roadmap: test both, then choose | Newer pipeline diagrams already assume the plugin |
| Plugin source | Task Management: not shared, code not reviewed, 7 tests | Screening Workflow: code read and run, 14 tests pass |
| PDF report | Task Management, Market: not built | Backend: already in code as a print view |
| Several images | PRD and Market: one image; batch later | Backend and UX: multi-image upload and queue, partly marked built |
| Heavy compression | Proposal slide 4: must be Inconclusive | Plugin gives the Q45 copy No strong signal |
| Decision names | PRD, W08 compared state: old names | Decided 22 Dec: the three names in section 1 |
| Per-image PDF | W08 wireframes show Download PDF | Decided: JSON only |
| Test set size | 50 (PRD, roadmap, Market) | 240 (Task Management), about 150 (Gaps) |
| Framework | Flask, decided 20 Dec | Newer brief and plugin docs: FastAPI |
| ID format | CASE-001 / EV-001 | C-0001 / EV-001 on some screens |
| User's title | Investigator | Analyst or reviewer (Q22, open) |

## 9. Open decisions

- **S1** Gate 1: the documentation was unclear, but the sandbox reading says all three models are needed.
- **S2, S3** Which engine and which cutoffs go in the demo.
- **S4** An AI-made image with no face can only be Inconclusive.
- **S5** Which face counts when there are several.
- **S6** Whether regional ELA should stay in the score.
- **S7** Licences for the three models.
- **Q17** Whether the finale shows a batch. **Q19** Outcome label style. **Q22** Investigator, analyst or reviewer. **Q24** "Runs on this device" wording if hosted.
- **UB-07** Cancelling analysis.
- **BU-03** How a real investigator is identified (Demo Investigator for now).
- **Ask the organizers:** pre-built code, pretrained weights, hosted copy, pitch length, projector, venue internet, handoff files.
