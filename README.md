![Sentinel Vision: media evidence authenticity triage for investigators](wireframe-prototype/static/brand/preview.png)

# Sentinel Vision

[![Tests](https://github.com/theabhishekkk/SENTINAL-AI-HACKATHON-PROJECT/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/theabhishekkk/SENTINAL-AI-HACKATHON-PROJECT/actions/workflows/tests.yml)

Sentinel Vision helps a cyber-cell investigator screen photo evidence for signs of manipulation or AI generation.
It runs on one computer, works offline after setup, and keeps the evidence there.

**The app screens; the investigator decides.**

Built by team Code Catalyst for the Surakshit Bharat Innovation Challenge, December 2026. It is a hackathon prototype,
not a certified forensic tool.

**Contents:** [Why](#why-it-exists) · [Features](#features) · [Screens](#screens) · [Set up](#set-up) · [Run](#run) ·
[Use](#work-through-a-case) · [How it screens](#how-a-photo-is-screened) · [Results](#practice-results) ·
[Limits](#limits) · [Architecture](#architecture) · [Data and privacy](#data-and-privacy) · [Tests](#tests) ·
[Problems](#common-problems) · [Folders](#what-is-where) · [Licences](#licences)

## Why it exists

Photos that reach a cyber cell have often been forwarded, which removes their details and lowers their quality. A tool
that only answers "real" or "fake" can mislead, and a false alarm can discredit a genuine complainant. Sentinel Vision
can say "Inconclusive", gives its reasons and records each step.

Each photo gets one of three outcomes:

| Outcome | Meaning |
|---|---|
| No Strong Signal | Every check that could run gave a low value. This does not show that the photo is real |
| Inconclusive | The photo isn't good enough for a firm result, or a check gave an unclear value |
| Flag for Review | At least one check gave a signal. A person should examine it |

If a needed model fails, the photo is marked **Failed** and gets no outcome.

## Features

- **Cases:** create, search, close and reopen cases, or start a linked child case.
- **Upload:** add several JPEG, PNG or WebP photos at once. Duplicates and unreadable files are refused.
- **Evidence record:** each photo gets an Evidence ID and a SHA-256 hash. The original is kept read-only.
- **Screening queue:** one photo at a time, with pause, resume, cancel and retry. The queue survives a restart.
- **Three separate checks:** AI-made photo, face swap, and edited area.
- **File and pixel checks:** camera details, edit history, AI labels, Content Credentials, hidden thumbnail, JPEG tables,
  repeated areas, grain and more. They never change the outcome.
- **Guided examination:** a case question, a scene checklist, points for and against, comparison of copies, and a second
  reviewer.
- **Decisions:** No Further Action, Refer for examination, or Additional evidence requested. Saved decisions cannot be
  edited; a new one is added instead.
- **Reports:** PDF through the browser's print window, and JSON. Closing a case keeps a numbered copy of the final report.
- **History:** case actions are recorded, and the database refuses changes to that record.

## Screens

A made-up case with a computer-drawn picture, screened by the real models. This shows the screens, not accuracy.

**Start**
![Start screen with buttons to create a case or open an existing one](docs/images/home.png)

**Review a photo**
![Review screen with the outcome, the three checks and the decision panel](docs/images/review.png)

**Case report**
![Report screen with Evidence IDs, hashes, findings and download buttons](docs/images/report.png)

## Set up

You need Python 3.11 or later, and internet for this part only. The models use about 2 GB of memory while running; we
used a laptop with 8 GB.

**1. Get the code and install it** (Windows PowerShell):

```powershell
git clone https://github.com/theabhishekkk/SENTINAL-AI-HACKATHON-PROJECT.git
cd SENTINAL-AI-HACKATHON-PROJECT
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

On macOS or Linux, use `.venv/bin/python` in place of `.venv\Scripts\python.exe` throughout.

**2. Add the converted model files.** They are too large for GitHub. Either copy the folder `.models/plugin/converted`
from a computer that has it, or make the files:

| File | Needed? | Made with |
|---|---|---|
| `smaug_int8.onnx`, `gend_w8.onnx` | Yes | [tools/convert_models.py](tools/convert_models.py). Needs about 8 GB of free disk and 6 GB of free memory |
| `trufor.onnx` | No. Without it, edits read "Not checked" | [tools/convert_trufor.py](tools/convert_trufor.py). Non-profit use only |

The steps are at the top of each script.

**3. Download the other models:**

```powershell
.venv\Scripts\python.exe prepare_models.py
```

It says if a file is still missing.

### Try it without the models

This needs only Flask and Pillow. **Its results are simulated.**

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r wireframe-prototype\requirements-local.txt
$env:SENTINEL_ENGINE = "stub"
cd wireframe-prototype
..\.venv\Scripts\python.exe run_local.py
```

## Run

On Windows, double-click `start-app.bat`. It opens the browser when the app is ready. Keep its window open.

Or start it by hand, then open http://127.0.0.1:8765:

```powershell
cd wireframe-prototype
..\.venv\Scripts\python.exe run_local.py
```

Loading the models can take a minute. Press Ctrl+C to stop the app.

| Setting | Default | Use |
|---|---|---|
| `SENTINEL_DATA` | `wireframe-prototype/data` | Where cases and evidence are stored |
| `SENTINEL_PORT` | `8765` | Port. `start-app.bat` always opens 8765 |
| `SENTINEL_INVESTIGATOR` | `Demo Investigator` | Name written in the case history |
| `SENTINEL_TRUFOR` | on | `0` switches off the edit check |
| `SENTINEL_ENGINE` | `plugin` | `plugin` for the real models, `stub` for simulated results |

### Screen one photo from the command line

```powershell
.venv\Scripts\python.exe -m sentinel_ai.cli photo.jpg
```

This prints the full result as JSON and saves the diagnostic pictures in `.evidence/cli_artifacts`. It does not create a
case.

## Work through a case

1. **Create a case** with a title. You can also write the question you want answered.
2. **Upload** the photos and confirm. They then get their Evidence IDs and hashes.
3. **Wait for the analysis.** You can pause or cancel it.
4. **Review** each photo: the outcome, its reasons, the file checks and the scene checklist.
5. **Save a decision** on each photo, or ask for more evidence.
6. **Close the case** with a final decision, then download the report.

## How a photo is screened

1. The file is checked and hashed. Models work on a copy, and the original is hashed again before screening ends.
2. Quality is measured: blur, light, contrast and compression.
3. Three checks each answer one question, with their own cutoffs:

   | Check | Models | Low below | Signal from |
   |---|---|---|---|
   | Was the whole photo made by AI? | Smaug and Community Forensics; the higher value counts | 0.50 | 0.90 |
   | Was a face swapped or altered? | GenD, on each face of at least 96 px, up to 5 | 0.65 | 0.80 |
   | Was an area added, removed or repainted? | TruFor (optional) | 0.70 | 0.90 |

4. The outcome is the first of these that applies:

   ```mermaid
   flowchart TD
       A[Photo screened] --> B{Did a needed model fail?}
       B -- Yes --> F[Failed, no outcome]
       B -- No --> C{Heavily compressed, or very blurred, dark or flat?}
       C -- Yes --> I[Inconclusive]
       C -- No --> D{Did any check give a signal?}
       D -- Yes --> R[Flag for Review]
       D -- No --> E{Is any check between its cutoffs?}
       E -- Yes --> I
       E -- No --> N[No Strong Signal]
   ```

**Checks are never averaged with each other**, so a low value in one cannot cancel a signal in another. The result also
names what was not checked.

Error-level (ELA), noise and frequency views are for looking only. Bright areas in the ELA view do not show where a photo
was edited.

**Accepted files:** JPEG, PNG or WebP, one still picture, up to 20 MB and 64 megapixels, at least 128 px on each side.

## Practice results

The complete engine on 234 practice photos that were not used to choose the cutoffs:

| Photos | Flag for Review | Inconclusive | No Strong Signal |
|---|---|---|---|
| 90 fakes | 63 | 10 | 17 |
| 86 real photos | 5 | 9 | 72 |
| 31 fakes, forwarded-style copy | 20 | 7 | 4 |
| 27 real photos, forwarded-style copy | 0 | 4 | 23 |

**This is not an accuracy claim.** The groups are small, real casework will look different, and these photos were run a
second time after two changes to the engine. [docs/screening-checks.md](docs/screening-checks.md) has the sources, the
results by type of fake and the details of that second run.

In that test, a photo took about 18 seconds on a laptop with an Intel i5-10210U and 8 GB of memory. It can take longer,
for example when the computer is busy.

To test your own photos, list them in a CSV with the columns `path,group,ground_truth` (`real` or `fake`):

```powershell
.venv\Scripts\python.exe -m sentinel_ai.evaluate photos.csv
```

Add `--variants copies` to also test messaging-style and screenshot-style copies, saved in the folder `copies`.

## Limits

- A result is a lead for an investigator, not proof. No check can show that a photo is real.
- A model's value is not a probability, and values from different checks cannot be compared.
- New AI tools, small or careful edits, faces under 96 px and heavily forwarded copies can be missed.
- Staged scenes, false captions and hidden AI watermarks are not detected.
- Content Credentials are only noticed; their signature is not verified.
- **There is no sign-in.** Names are typed or come from a setting. Do not put the app on a public network with real
  evidence.

## Architecture

```mermaid
flowchart LR
    U[Investigator's browser] --> W[Flask app<br/>wireframe-prototype/sentinel]
    W --> DB[(SQLite: cases, decisions, history)]
    W --> FS[(Read-only originals)]
    W --> Q[Queue, one photo at a time]
    Q --> E[Screening plugin<br/>sentinel_ai]
    E --> M[Local models<br/>.models]
```

| Part | Built with |
|---|---|
| App | Python, Flask, Jinja, plain CSS and JavaScript |
| Storage | SQLite and files on disk |
| Models | ONNX Runtime, PyTorch, Transformers |
| Picture checks | OpenCV, NumPy, Pillow |

[BACKEND.md](wireframe-prototype/BACKEND.md) explains the backend. To use another engine, extend `ScreeningEngine` and
pass it to `create_app`.

## Data and privacy

- Photos are screened on this computer and are not sent to any online service.
- The app listens only on `127.0.0.1`, so other computers cannot open it.
- GPS is noted as present, but the location is not shown or saved in the record. It stays inside the original file.
- **Files are not encrypted by the app.** Protect the computer and its disk.
- **Backup:** close the app, then copy the whole data folder. Do not move the project folder once it holds cases, because
  file locations are saved as full paths.
- Before upgrading an older database, the app keeps a copy beside it, named `sentinel.sqlite3.before-upgrade`.

The data folder, model files and environment are left out of Git.

## Tests

```powershell
.venv\Scripts\python.exe wireframe-prototype\tests\test_backend.py
.venv\Scripts\python.exe -m pytest tests
cd wireframe-prototype
..\.venv\Scripts\python.exe smoke_test.py
```

The first runs 21 backend tests, the second 62 tests of the plugin and the app, and the third checks the older demo.
They do not need the model files. GitHub runs all three on every push.

## Common problems

| Problem | What to do |
|---|---|
| Photos stay on "Waiting" | A model can't load. Open Settings to see which one, then run `prepare_models.py` |
| "Still missing: smaug_int8.onnx" | Add the converted files, step 2 of [Set up](#set-up) |
| Edits read "Not checked" | TruFor is not installed or is switched off. The other checks still work |
| The port is already in use | Close the other copy, or set `SENTINEL_PORT` |
| The browser can't open the page | Wait for the models to load, and keep the app's window open |

## What is where

| Folder or file | Contents |
|---|---|
| `wireframe-prototype/` | The case app. `sentinel/` is its backend |
| `sentinel_ai/` | The screening plugin: models, quality checks and the outcome rules |
| `tests/` | Tests for the plugin and the app running on it |
| `tools/` | Scripts that make the converted model files |
| `docs/` | The screening checks, results and licences, a summary of the planning boards, and the README pictures |
| `project-docs/` | Requirements, project document, plugin document and gap analysis (PDF) |
| `excalidraw/` | Copies of the planning boards and their updates |
| `Resources/`, `code/` | Hackathon documents and the original notebook |
| `app.py`, `screening.py`, `evaluate.py`, `templates/`, `static/` | The first single-photo workbench, kept for reference |
| `start-app.bat`, `prepare_models.py` | Start the app; download the models |

Some planning documents describe earlier versions. Where they differ, this README and
[docs/screening-checks.md](docs/screening-checks.md) are current.

## What could come next

- Measure accuracy on a larger set of labelled photos that is close to real casework.
- Add sign-in, so that names in the record are confirmed.
- Verify Content Credentials signatures.
- Compare JPEG tables with a library of known cameras and apps.

## Licences

This repository has no licence of its own yet, so ask the team before reusing the code. The models keep their own
licences:

| Model | Licence |
|---|---|
| [Smaug AI image detector](https://huggingface.co/abacusai/Smaug-AI-Image-Detector) | Apache 2.0 |
| [Community Forensics, frontier version](https://huggingface.co/Thermostatic/community-forensics-frontier-detector-2026-08) | MIT |
| [GenD, CLIP ViT-L/14](https://huggingface.co/yermandy/GenD_CLIP_L_14) | MIT |
| [TruFor](https://github.com/grip-unina/TruFor), GRIP-UNINA | **Non-profit use only.** Set `SENTINEL_TRUFOR=0` for any other use |
| [YuNet face detector](https://huggingface.co/opencv/face_detection_yunet) | See its page |

Full credits are in [docs/screening-checks.md](docs/screening-checks.md#models-and-licences).
