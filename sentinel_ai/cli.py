import argparse
import json
from pathlib import Path

from sentinel_ai import EngineConfig, SentinelEngine


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Sentinel Vision AI plugin on a local image.")
    parser.add_argument("image", nargs="?", help="Path to JPEG/PNG/WebP image.")
    parser.add_argument("--artifacts", default=".evidence/cli_artifacts", help="Folder for ELA/FFT/blur PNG outputs.")
    parser.add_argument("--offline", action="store_true", help="Kept for older commands: runs are always offline now.")
    parser.add_argument("--prefetch", action="store_true", help="Download and cache enabled models locally. The only option that uses the network.")
    parser.add_argument("--allow-no-face", action="store_true", help="Allow decisive scores on non-face scenes.")
    args = parser.parse_args()

    cfg = EngineConfig(
        local_files_only=not args.prefetch,
        require_face_for_decisive=(not args.allow_no_face),
    )
    engine = SentinelEngine(cfg)

    if args.prefetch:
        print("Prefetching models into", cfg.cache_dir)
        print(json.dumps(engine.prefetch_models(), indent=2))
        if not args.image:
            return

    if not args.image:
        parser.error("Provide an image path or use --prefetch.")

    def progress(stage: str, state: str, detail: str) -> None:
        print(f"  [{stage:<10}] {state.upper():<8} | {detail}")

    print(f"\nAnalysing: {args.image}")
    result = engine.analyze(args.image, artifact_dir=Path(args.artifacts), on_stage=progress)
    print("\n--- RESULT JSON ---")
    print(json.dumps(result.to_dict(), indent=2))


if __name__ == "__main__":
    main()
