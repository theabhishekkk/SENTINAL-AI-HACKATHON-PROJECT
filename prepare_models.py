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
        enabled = [spec for spec in DEFAULT_MODEL_REGISTRY.values() if spec.enabled_by_default]
        converted = [spec for spec in enabled if spec.backend in ("onnx_smaug", "onnx_gend", "onnx_trufor")]
        plugins = [spec for spec in enabled if spec not in converted]
        for directory in executor.map(download_plugin, plugins):
            print(f"Cached {directory}")
    print("Cached", hf_hub_download("opencv/face_detection_yunet", "face_detection_yunet_2023mar.onnx",
                                    revision=YUNET_REVISION, local_dir=MODEL_CACHE))
    absent = [spec for spec in converted if not (MODEL_CACHE / "converted" / spec.onnx_filename).is_file()]
    missing = [spec.onnx_filename for spec in absent if spec.required]
    if any(not spec.required for spec in absent):
        print("The optional edit finder is not installed, so edits will read Not checked. See tools/convert_trufor.py.")
    if missing:
        raise SystemExit(f"\nStill missing: {', '.join(missing)}. Copy .models/plugin/converted from a computer that has it, "
                         "or make the files with tools/convert_models.py (see the top of that file).")
