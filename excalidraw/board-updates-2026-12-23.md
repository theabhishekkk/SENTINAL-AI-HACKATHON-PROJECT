# Board updates, 23 Dec 2026

Workspace: https://app.excalidraw.com/o/uFeGMN20cw/oEmViLqKB2

## Rules for applying

- The old text comes from a 22 Dec copy. Find it on the live board first. If it has changed or is gone, skip that edit and list it.
- Change only the text named here. Do not move, delete or restyle anything else, and do not touch an element someone else is editing.
- Do one board, check that it saved, then go on to the next.
- "App branch" means `feat/case-app-with-plugin`. It runs on Abhishek's laptop and is **not committed or pushed yet**. Keep that wording until it is pushed.
- Never write an accuracy figure, "verified authentic" or "0% false alarms".

## 1. Forensic Image Verification Gaps

**Frame 2 · Result**

| Old | New |
|---|---|
| Our app fully covers 3 of 38 checks, partly covers 13 and misses 22 | Our app (app branch, 23 Dec) fully covers 21 of 38 checks, partly covers 15 and misses 2 |
| The biggest gap is stage 4: the app gives no help with what the photo actually shows. | The biggest gap now is accuracy: it has not been measured on labelled photos. |
| Done: 3 | Done: 21 |
| Partly: 13 | Partly: 15 |
| Missing: 22 | Missing: 2 |
| Protecting the original, recording file details, and handling model failures safely. | Case question, file details, scene checklist, for and against lists, second review, report. |
| Metadata, format, noise, compression, AI detection, reporting and similar. | AI detection, pixel checks, copies, C2PA, documents, group photos and similar. |
| Scene checks, file history, pasted areas, documents, origin, second review and more. | Exact camera match, and hidden AI watermarks. |

**Frame 3 · Checks: file and camera** ("Our app" and "Detail" columns)

| Check | Old status | New status | New detail |
|---|---|---|---|
| Define the question | Missing | Done | Written on the case: what to check and why |
| Set two possibilities | Missing | Done | Both are shown with the case question |
| Is the photo good enough? | Partly | Done | Blur, light, contrast, compression and face size are measured |
| Protect the original | Done | Done | No change |
| File format | Partly | Done | Compared with the source the investigator selects |
| Metadata | Partly | Done | Adds camera settings; GPS is noted as present, not shown |
| File name and size | Done | Done | No change |
| Thumbnail | Missing | Done | Hidden preview compared with the photo |
| Inside the file | Missing | Done | Leftover data after the image is reported |
| JPEG fingerprint | Missing | Partly | Tables are read; no library of cameras or apps to compare with |
| Compression history | Partly | Partly | Signs of a second save; limits set on 9 pictures |
| Noise pattern | Partly | Partly | Grain map of the whole photo; limits set on 9 pictures |
| Camera match (PRNU) | Missing | Missing | No change |

**Frame 4 · Checks: scene and conclusion**

| Check | Old status | New status | New detail |
|---|---|---|---|
| Light and shadows | Missing | Done | Guided question; the investigator answers |
| Perspective and scale | Missing | Done | Guided question; the investigator answers |
| Focus and lens | Missing | Done | Guided question; the investigator answers |
| Human details | Missing | Done | Guided questions on skin, hair, hands, ears and teeth |
| Time, place, physics | Missing | Done | Guided question; the investigator answers |
| Staged scene | Missing | Partly | Guided question; needs information from outside the photo |
| AI-made or face swap | Partly | Partly | No change |
| Copy, paste or clone | Missing | Partly | Marks repeated areas; cannot find content pasted from another photo |
| Other copies and first source | Missing | Partly | Compares copies in the same case only |
| Content credentials (C2PA) | Missing | Partly | Presence is detected; the signature is not verified |
| Weigh the evidence | Partly | Done | Separate lists of points for and against |
| Report with limits | Partly | Done | Gives reasons and limits; no score out of 100 |
| Second expert review | Missing | Done | A second named person agrees or disagrees |
| Record every step | Partly | Done | Methods, answers and names are saved. No sign-in yet |

**Frame 5 · Extra checks from the PDF**

Old: "Plugin" is the team's sentinel_ai code in the sandbox. The app does not use it yet.
New: "Plugin" is the team's sentinel_ai code. The app branch now uses it as its screening engine.

Change the "Our app" column only.

| Check | Old status | New status | New detail |
|---|---|---|---|
| Edit history (XMP) | Missing | Done | Saved editing steps are read |
| Hidden AI watermark | Missing | Missing | No change |
| Visible AI marks | Missing | Done | Guided question reminds the investigator to look |
| Camera colour pattern (CFA) | Missing | Partly | Checked; limits set on 9 pictures |
| Frequency pattern (FFT) | Partly | Partly | No change |
| Documents and screenshots | Missing | Partly | Warning and a guided question; no automatic document check |
| Every face in a group | Missing | Partly | Up to 4 more faces are checked one by one |
| Photos without a face | Partly | Partly | Always Inconclusive; still untested |
| Failure and disagreement | Done | Done | An invalid model score is now a failure, in the plugin too |
| Accuracy and cutoffs | Partly | Partly | Test script ready; labelled photos still needed |
| Screenshots and forwards | Partly | Partly | Test script makes both kinds of copy; not yet run at scale |

**Frame 6 · PDF compared with our code**

| Point | New text |
|---|---|
| "Strictly offline" | Fixed on the app branch: the plugin is offline by default. Only the download command goes online. |

**Frame 7 · What we should add.** Add one note beside the title:
> 23 Dec: built on the app branch: scene checklist, file history, unsuitable-photo warnings, case question, second reviewer, for and against lists. Next: the labelled-photo test.

## 2. Screening Workflow

**Frame 21 · Issues and plug-in checklist.** Add one note beside the title:
> 23 Dec: issues 1 to 6 are fixed on the app branch. Transparent images are flattened on white, model paths are absolute and model versions are pinned. SigLIP2's weight is still open.

**Frame 22 · Wrap-up: where we are**

| Old | New |
|---|---|
| New AI plugin · tested, not connected | New AI plugin · connected on the app branch |
| Runs offline in the sandbox. Three bugs fixed on 22 Dec. All 14 tests pass. | Runs offline inside the case app. All 62 automated tests pass on 23 Dec (47 plugin and case, 15 backend). |

**Frame 20 · Test results.** Keep the table: it records the 22 Dec run. Add one note:
> 23 Dec, app branch: test_face_q45.jpg is now Inconclusive because of heavy compression (value 5.6, unchanged). The other two originals are unchanged. This is not an accuracy result.

**Frame 23 · Plugin bug fixes**

| Old | New |
|---|---|
| Issues 4, 5 and 6 in frame 21 are also open. | Issues 4, 5 and 6 in frame 21 are fixed on the app branch. |

**Frame 18 · Open decisions.** Add one note. The decisions stay open:
> 23 Dec, for S2, S3 and S5: the app branch uses the plugin with 0.40 / 0.75. The largest face is scored, and up to 4 others are checked and can only turn No strong signal into Inconclusive. The team still has to confirm.

## 3. Task Management

Use "Requires validation", not "Completed and verified": a second person has not checked these.

| Task | New status text |
|---|---|
| 1.01 (plugin source shared) | Requires validation · in the repo, pull request #1 |
| 1.13 Run fully offline | Requires validation · offline by default; repeat with Wi-Fi off |
| 1.15 Test failures | Requires validation · invalid score is now tested |
| 1.16 Heavily compressed image must be Inconclusive | Requires validation · fixed on the app branch; the Q45 photo is Inconclusive |
| L.01 Connect the plugin to the backend | Requires validation · app branch |
| L.04 Run the plugin in one worker | Requires validation · app branch |
| L.05 Sequential processing queue | Requires validation · in the app |
| L.06 Show progress while an image is screened | Requires validation · in the app |
| L.08 Technical failure and retry | Requires validation · a failed image has no outcome and can be retried |
| L.12 PDF report | Requires validation · printed from the report page |
| L.13 Cache the models for offline use | Requires validation · pinned versions |
| Phase 7: PDF and JSON reports | Requires validation · both in the app |

Leave alone: the dataset (Phase 2), Phases 3 to 6 and every benchmark value. No results exist.

**T-01 (Divya's card).** Do not edit the card. Add a note beside it:
> 23 Dec: a working version of this is in the app branch, `sentinel/plugin_engine.py`. Please check it against your draft.

## 4. Backend Workflow

**Task board**

| Card | Change |
|---|---|
| BE-01 Screening has no defined interface | Move nothing. Add: "Built on the app branch; waiting for T-01 to be agreed." |
| BU-16 Analysis cannot be cancelled | No change. Still not built. |
| BU-18 Outcome labels | Move nothing. Add: "The app uses one spelling: No strong signal, Inconclusive, Flag for review. Ready to close if the team agrees (Q19)." |

**What is stored · SQLite and files.** Add one note. A sync check compares this frame with `sentinel/db.py`, so leave the drawn tables alone until the branch is merged:
> 23 Dec, app branch adds three append-only tables: exam_records (question, checklist, second review, copy answers), file_checks (file and pixel findings), final_reports (one kept report per close).

## 5. UX Workflow

Add notes only; the wireframes can be redrawn after the team has seen the screens.

| Screen | Note |
|---|---|
| W02 Case | 23 Dec, app branch: adds the case question and the list of unfinished work. |
| W08 Review | 23 Dec, app branch: adds file and pixel checks, the 10-question scene checklist, points for and against, copies in the case, and second review. |
| W10 Reports | 23 Dec, app branch: adds reasons, limits, names and unfinished work. A report copy is kept each time a case closes. |

## 6. AI screening workflow

| Frame | Old | New |
|---|---|---|
| Worked example · Two real test photos | The plugin is not connected to our app yet | The plugin is connected to our app on the app branch |
| SOP automation · Repetitive tasks | Exports all results as JSON; a readable PDF is missing | Exports all results as JSON; the report page prints to PDF |

## 7. Screening Pipelines and AI Tasks

| Frame | Old | New |
|---|---|---|
| Mundane tasks AI can take over safely | JSON export works; a readable PDF is missing (SOP automation). | JSON export works; the report page prints to PDF. |

## 8. Sentinel Vision PRD

**Frame 4 · Workflow.** This changes a requirement, so the team must confirm the cutoffs (S3) first. Until then, add a note only:
> 23 Dec: the app branch uses 0.40 and 0.75, not 0.35 and 0.65. Team to confirm (S3).

## 9. Market Analysis and Build Plan

**Frame 10 · How global apps work**

| Old | New |
|---|---|
| Our app takes one image at a time. | Our app accepts many images and screens them one at a time. |

**Frame 7 · Proposed workflow.** Add one note:
> 23 Dec: check the orange steps against the app branch before the pitch; several are now built.

## No change

- Workflow Issues & Team Notes: a record of the 20 Dec review.
- Hosting & Presentation Findings: nothing in this work changes it.
- Presentation showcase: Excalidraw's own template.
