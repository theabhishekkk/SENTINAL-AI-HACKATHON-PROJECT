# Sentinel Vision

Sentinel Vision helps a cyber-cell investigator screen photo evidence for signs of manipulation or AI generation.
It runs on one computer, and evidence stays there. **The app screens; the investigator decides.**

Each photo gets one of three outcomes:

| Outcome | Meaning |
|---|---|
| No Strong Signal | Every check that could run gave a low value. This does not show that the photo is real |
| Inconclusive | The photo isn't good enough for a firm result, or a check gave an unclear value |
| Flag for Review | At least one check gave a signal. A person should examine it |

## Run it

You need Python 3.11 or later. Run these once, with internet, from the repo folder (Windows PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe prepare_models.py
```

Two of the models are converted files that are too large for GitHub. Copy the folder `.models/plugin/converted` from a
computer that has it, or make the files once with [tools/convert_models.py](tools/convert_models.py).

The optional edit check needs one more file: see [tools/convert_trufor.py](tools/convert_trufor.py).

After that it works offline:

```powershell
cd wireframe-prototype
..\.venv\Scripts\python.exe run_local.py
```

Or double-click `start-app.bat`, which starts the app and opens the browser when it is ready.

Open http://127.0.0.1:8765. On macOS or Linux, use `.venv/bin/python` instead.

To try the screens without the models, set `SENTINEL_ENGINE=stub`. Its results are simulated.

| Setting | Default | Use |
|---|---|---|
| `SENTINEL_DATA` | `wireframe-prototype/data` | Where cases and evidence are stored |
| `SENTINEL_PORT` | `8765` | Port |
| `SENTINEL_INVESTIGATOR` | `Demo Investigator` | Name written in the case history |
| `SENTINEL_TRUFOR` | on | `0` switches off the edit check. TruFor's licence allows non-profit use only |
| `SENTINEL_ENGINE` | `plugin` | `plugin` for the real models, `stub` for simulated results |

**Backup:** close the app, then copy the whole data folder. Before upgrading an older database, the app keeps a copy
beside it, named `sentinel.sqlite3.before-upgrade`.

## How a photo is screened

1. The file is checked, given an Evidence ID and hashed with SHA-256. The original is never changed.
2. Separate checks each answer one question, with their own cutoffs:

   | Check | Models | Signal from |
   |---|---|---|
   | Was the whole photo made by AI? | Smaug and Community Forensics; either one is enough | 0.90 |
   | Was a face swapped or altered? | GenD, on each face of at least 96 px, up to 5 | 0.80 |
   | Was an area added, removed or repainted? | TruFor (optional, non-profit use only) | 0.90 |

3. **Checks are never averaged with each other.** One signal is enough for Flag for Review. All low is No Strong Signal,
   and the result names what was not checked. Anything between is Inconclusive.
4. A heavily compressed, very blurred, dark or flat photo is Inconclusive. The reason says if a check still gave a signal.
5. If a needed model fails, the photo is Failed. It never gets an outcome.

Error-level (ELA), noise and frequency views are shown for looking only. They are not scored, and bright areas in the
ELA view do not show where a photo was edited. File and pixel checks are listed for the investigator and never change
the outcome.

## Limits

- The cutoffs come from a small practice set, described in [docs/screening-checks.md](docs/screening-checks.md). They
  are not a measured accuracy, and a model's value is not a probability.
- New AI tools, small edits and heavily forwarded copies can be missed.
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
| `docs/` | The screening checks, results and licences, and a summary of the planning boards |
| `tools/` | Scripts that make the converted model files |
| `Resources/`, `code/` | Hackathon documents and the original notebook |
