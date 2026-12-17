"""Fetch pinned weights and configuration before running the offline application."""

from concurrent.futures import ThreadPoolExecutor

from huggingface_hub import snapshot_download

from screening import MODEL_DIR, MODEL_SPECS


def download(spec):
    model_id, revision, _ = spec
    return snapshot_download(
        repo_id=model_id,
        revision=revision,
        local_dir=MODEL_DIR / model_id.split("/")[-1],
        allow_patterns=["config.json", "preprocessor_config.json", "model.safetensors"],
    )


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=3) as executor:
        for directory in executor.map(download, MODEL_SPECS):
            print(f"Cached {directory}")
