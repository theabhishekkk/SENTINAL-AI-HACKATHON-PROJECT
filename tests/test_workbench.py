import re
from hashlib import sha256
from io import BytesIO

import numpy as np
import pytest
from PIL import Image

from app import create_app
from plugin_screening import PluginEngine
from sentinel_ai import EngineConfig, PluginSpec, SentinelEngine
from sentinel_ai.plugins.base import MockDetectorPlugin


class StubEnsemble:
    def score(self, model_id, views):
        return {name: 0.9 for name in views}, "cpu"


def picture(size=(320, 320)):
    pixels = np.random.default_rng(1).integers(30, 225, (size[1], size[0], 3), dtype=np.uint8)
    output = BytesIO()
    Image.fromarray(pixels).save(output, "PNG")
    return output.getvalue()


def plugin_engine(scores=(0.95, 0.95, 0.95), fail=False):
    config = EngineConfig()
    plugins = [MockDetectorPlugin(PluginSpec(f"mock_{i}", f"mock/model-{i}", task=task), config, score, fail)
               for i, (score, task) in enumerate(zip(scores, ("origin", "origin", "face")))]
    return PluginEngine(SentinelEngine(config, custom_plugins=plugins))


class BrokenInstall(PluginEngine):
    def analyze(self, path, artifact_dir):
        raise ImportError("onnxruntime")


def scan(tmp_path, plugin, raw, engine="plugin"):
    client = create_app(tmp_path, StubEnsemble(), plugin).test_client()
    token = re.search(r'name="form_token" value="([^"]+)"', client.get("/").text).group(1)
    data = {"form_token": token, "image": (BytesIO(raw), "sample.png")}
    if engine:
        data["engine"] = engine
    return client, token, client.post("/scan", data=data)


def test_plugin_scan_review_and_export(tmp_path):
    raw = picture()
    client, token, response = scan(tmp_path, plugin_engine(), raw)
    assert response.status_code == 303
    page = client.get(response.location)
    assert page.status_code == 200
    assert "Flag for Review" in page.text and "Sentinel AI plugin" in page.text
    for name in ("original", "ela", "noise", "fft"):
        assert client.get(f"{response.location}/preview/{name}").data.startswith(b"\x89PNG")
    saved = client.post(f"{response.location}/decision",
                        data={"form_token": token, "decision": "Refer to Lab", "notes": "Check source."})
    assert saved.status_code == 303
    report = client.get(f"{response.location}/report").json
    assert report["sha256"] == sha256(raw).hexdigest()
    assert report["review"]["decision"] == "Refer to Lab"
    assert [model.get("vote") for model in report["models"]] == ["Signal", "Signal", None]      # no face to check
    assert "artifacts" not in report["diagnostics"]


@pytest.mark.parametrize("engine", [plugin_engine(fail=True), BrokenInstall()])
def test_plugin_failure_is_inconclusive(tmp_path, engine):
    client, _, response = scan(tmp_path, engine, picture())
    report = client.get(f"{response.location}/report").json
    assert report["outcome"] == "Inconclusive" and report["score"] is None
    assert client.get(response.location).status_code == 200


def test_ensemble_stays_the_default(tmp_path):
    client, _, response = scan(tmp_path, plugin_engine(), picture(), engine=None)
    report = client.get(f"{response.location}/report").json
    assert report["engine"] == "Proposal ensemble"
    assert report["models"][0]["model"].startswith("dima806/")


@pytest.mark.parametrize("raw,engine", [(b"not an image", "plugin"), (picture((64, 64)), "plugin"),
                                         (picture(), "unknown")])
def test_bad_input_is_rejected(tmp_path, raw, engine):
    assert scan(tmp_path, plugin_engine(), raw, engine)[2].status_code == 400
