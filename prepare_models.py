"""Fetch pinned weights and configuration before running the offline application."""

from concurrent.futures import ThreadPoolExecutor

from huggingface_hub import hf_hub_download, snapshot_download

from screening import MODEL_DIR, MODEL_SPECS
from sentinel_ai.config import DEFAULT_MODEL_REGISTRY, MODEL_CACHE

YUNET_REVISION = "3cc26e7f1014a5ee5d74a42acee58bafc9d0a310"


def download(spec):
    model_id, revision, _ = spec
    return snapshot_download(
        repo_id=model_id,
        revision=revision,
        local_dir=MODEL_DIR / model_id.split("/")[-1],
        allow_patterns=["config.json", "preprocessor_config.json", "model.safetensors"],
    )


def download_plugin(spec):
    weights = [spec.onnx_filename, "calibrator.json"] if spec.onnx_filename else ["model.safetensors"]
    return snapshot_download(
        repo_id=spec.hf_model_id,
        revision=spec.revision,
        cache_dir=MODEL_CACHE,
        allow_patterns=["config.json", "preprocessor_config.json", *weights],
    )


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=3) as executor:
        for directory in executor.map(download, MODEL_SPECS):
            print(f"Cached {directory}")
        plugins = [spec for spec in DEFAULT_MODEL_REGISTRY.values() if spec.enabled_by_default]
        for directory in executor.map(download_plugin, plugins):
            print(f"Cached {directory}")
    print("Cached", hf_hub_download("opencv/face_detection_yunet", "face_detection_yunet_2023mar.onnx",
                                    revision=YUNET_REVISION, local_dir=MODEL_CACHE))
