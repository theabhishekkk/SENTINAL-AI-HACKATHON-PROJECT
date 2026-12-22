# Sentinel Vision

Sentinel Vision helps a cyber-cell investigator screen photo evidence for signs of manipulation or AI generation.
It runs on one computer, and evidence stays there. **The app screens; the investigator decides.**

Each photo gets one of three outcomes:

| Outcome | Meaning |
|---|---|
| No Strong Signal | The models agree and found little. This does not show that the photo is real |
| Inconclusive | The photo isn't good enough, has no clear face, or the models disagree |
| Flag for Review | The models agree on a strong signal. A person should examine it |

## Run it

You need Python 3.11 or later. Run these once, with internet, from the repo folder (Windows PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe prepare_models.py
```

After that it works offline:

```powershell
cd wireframe-prototype
..\.venv\Scripts\python.exe run_local.py
```

Open http://127.0.0.1:8765. On macOS or Linux, use `.venv/bin/python` instead.

To try the screens without the models, set `SENTINEL_ENGINE=stub`. Its results are simulated.

| Setting | Default | Use |
|---|---|---|
| `SENTINEL_DATA` | `wireframe-prototype/data` | Where cases and evidence are stored |
| `SENTINEL_PORT` | `8765` | Port |
| `SENTINEL_INVESTIGATOR` | `Demo Investigator` | Name written in the case history |
| `SENTINEL_ENGINE` | `plugin` | `plugin` for the real models, `stub` for simulated results |

**Backup:** close the app, then copy the whole data folder. Before upgrading an older database, the app keeps a copy
beside it, named `sentinel.sqlite3.before-upgrade`.

## How a photo is screened

1. The file is checked, given an Evidence ID and hashed with SHA-256. The original is never changed.
2. Three models score it: SwinV2 (40%), Community Forensics (35%) and SigLIP2 (25%).
3. Error-level and noise checks count for 8% of the combined value; the models count for 92%.
4. Below 0.40 is No Strong Signal. From 0.75 is Flag for Review. Anything between, a poor photo, or models that
   disagree is Inconclusive.

## Limits

- **Accuracy has not been measured yet** on labelled photos. The weights and cutoffs are the team's working values.
- A photo without a clear face can only be Inconclusive.
- There is no sign-in. Do not put the app on a public network with real evidence.
- A result is a lead for an investigator, not proof.

To measure accuracy, list photos in a CSV with the columns `path,group,ground_truth` (`real` or `fake`):

```powershell
.venv\Scripts\python.exe -m sentinel_ai.evaluate photos.csv
```

## Tests

```powershell
.venv\Scripts\python.exe wireframe-prototype\tests\test_backend.py
.venv\Scripts\python.exe -m pytest tests
```

GitHub runs both on every push, along with a check of the older demo.

## What is where

| Folder | Contents |
|---|---|
| `wireframe-prototype/` | The case app. `sentinel/` is its backend; see [BACKEND.md](wireframe-prototype/BACKEND.md) |
| `sentinel_ai/` | The screening plugin: models, quality checks and the outcome rules |
| `tests/` | Tests for the plugin and the app running on it |
| `app.py`, `templates/`, `static/` | The first single-photo workbench |
| `docs/` | Summary of the team's planning boards |
| `Resources/`, `code/` | Hackathon documents and the original notebook |
