"""Run the local Sentinel Vision build: python run_local.py  →  http://127.0.0.1:8765

Data (SQLite file, originals, working copies) goes to ./data unless SENTINEL_DATA says otherwise.
Screening uses the sentinel_ai plugin from the repo root. SENTINEL_ENGINE=stub gives simulated results instead.
There is no automatic fallback: if a real model can't load, images wait in the queue and Settings says why.
"""
import logging
import os
import sys
from pathlib import Path

from sentinel.screening import StubEngine
from sentinel.web import create_app

HERE = Path(__file__).resolve().parent


def make_engine():
    choice = os.environ.get("SENTINEL_ENGINE", "plugin")
    if choice == "stub":
        return StubEngine(float(os.environ.get("SECONDS_PER_STAGE", "1.2")))
    if choice != "plugin":
        raise SystemExit("SENTINEL_ENGINE must be plugin or stub.")
    sys.path.insert(0, str(HERE.parent))
    from sentinel.plugin_engine import PluginEngine
    from sentinel_ai import EngineConfig, SentinelEngine
    config = EngineConfig()
    if os.environ.get("SENTINEL_TRUFOR") == "0":          # its licence allows non-profit use only
        config.enabled_plugins.remove("trufor_edit")
    print("Loading and testing the screening models. This can take a minute.", flush=True)
    return PluginEngine(SentinelEngine(config))


app = create_app(os.environ.get("SENTINEL_DATA", str(HERE / "data")), engine=make_engine())

if __name__ == "__main__":
    # The open page asks for the status every 3 seconds. Hide those lines so the screening values stay readable.
    logging.getLogger("werkzeug").addFilter(lambda r: not ("GET /api/status " in r.getMessage() and '" 200' in r.getMessage()))
    app.config["TRUSTED_HOSTS"] = ["127.0.0.1", "localhost"]     # refuse other names pointed at this computer
    app.run(host="127.0.0.1", port=int(os.environ.get("SENTINEL_PORT", "8765")), debug=False, threaded=True)
