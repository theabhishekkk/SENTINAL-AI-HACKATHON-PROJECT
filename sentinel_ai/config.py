from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


MODEL_CACHE = Path(__file__).resolve().parents[1] / ".models" / "plugin"


@dataclass(frozen=True)
class PluginSpec:
    plugin_id: str
    hf_model_id: str
    weight: float
    required: bool = True
    enabled_by_default: bool = True
    view_mode: str = "scene"  # "scene" (full-frame trained) | "face_centric" (portrait trained)
    backend: str = "hf"  # "hf" (transformers) | "onnx_commfor" (onnxruntime + calibrator.json)
    onnx_filename: Optional[str] = None
    revision: Optional[str] = None  # Pinned Hugging Face commit
    positive_labels: tuple[str, ...] = (
        "fake", "deepfake", "ai", "ai_generated", "ai-generated",
        "artificial", "generated", "synthetic", "spoof", "manipulated",
    )
    negative_labels: tuple[str, ...] = (
        "real", "human", "hum", "authentic", "realism", "genuine",
    )


DEFAULT_MODEL_REGISTRY: Dict[str, PluginSpec] = {
    # Primary (40%): Hierarchical SwinV2 architecture (strong on both wide shots & faces)
    "swinv2_detector": PluginSpec(
        plugin_id="swinv2_detector",
        hf_model_id="haywoodsloan/ai-image-detector-deploy",
        revision="4ae1822603cb1ec980c217cfde1ef1b8e0477a16",
        weight=0.40,
        required=True,
        enabled_by_default=True,
        view_mode="scene",
        backend="hf",
    ),
    # Secondary (35%): Compression-robust Frontier ViT-S/16 ONNX (43.8 MB, fast on CPU)
    "commfor_frontier": PluginSpec(
        plugin_id="commfor_frontier",
        hf_model_id="Thermostatic/community-forensics-frontier-detector-2026-08",
        revision="16db135220b318d811b207db576d90368980b595",
        weight=0.35,
        required=True,
        enabled_by_default=True,
        view_mode="scene",
        backend="onnx_commfor",
        onnx_filename="community_forensics_frontier_fp16.onnx",
    ),
    # Tertiary (25%): 3-class SigLIP2 (separates Deepfake vs AI vs Real; face-centric on wide shots)
    "siglip2_3class": PluginSpec(
        plugin_id="siglip2_3class",
        hf_model_id="prithivMLmods/AI-vs-Deepfake-vs-Real-Siglip2",
        revision="4b0c6081b9c9d890cf0251d7a5e736adc10f2d49",
        weight=0.25,
        required=True,
        enabled_by_default=True,
        view_mode="face_centric",
        backend="hf",
    ),
    # Optional legacy ViT specialist (kept toggleable for M18 ablations)
    "vit_deepfake_v2": PluginSpec(
        plugin_id="vit_deepfake_v2",
        hf_model_id="prithivMLmods/Deep-Fake-Detector-v2-Model",
        revision="3a99ae26f52c7ac7c3a53103b6cf3a8b617f7093",
        weight=0.20,
        required=False,
        enabled_by_default=False,
        view_mode="face_centric",
        backend="hf",
    ),
    # M18 Baseline model (disabled in prod ensemble; enabled in eval_m18.py)
    "dima806_baseline": PluginSpec(
        plugin_id="dima806_baseline",
        hf_model_id="dima806/deepfake_vs_real_image_detection",
        revision="29e4cf9efc543845610045f6ba7e88e5cf9d9301",
        weight=1.0,
        required=False,
        enabled_by_default=False,
        view_mode="scene",
        backend="hf",
    ),
}


@dataclass
class EngineConfig:
    # Runtime & offline cache (M19)
    device: str = "auto"  # "auto" | "cuda" | "cpu"
    cache_dir: Optional[str] = str(MODEL_CACHE)
    local_files_only: bool = True   # Offline. Only a model download (cli.py --prefetch) turns this off
    yunet_onnx_path: Optional[str] = str(MODEL_CACHE / "face_detection_yunet_2023mar.onnx")

    # Intake limits (M04 / Q2)
    allowed_formats: tuple[str, ...] = ("JPEG", "PNG", "WEBP")
    max_file_size_bytes: int = 20 * 1024 * 1024  # 20 MB
    max_megapixels: float = 24.0
    max_frames: int = 1

    # Image quality & face suitability thresholds (M07)
    min_width: int = 128
    min_height: int = 128
    min_face_size_px: int = 64
    blur_laplacian_low: float = 40.0
    brightness_low: float = 35.0
    brightness_high: float = 230.0
    contrast_low: float = 18.0
    recompression_bpp_low: float = 0.65
    heavy_compression_inconclusive: bool = True  # Proposal slide 4 and task 1.16
    require_face_for_decisive: bool = True  # Per M07: missing suitable face -> Inconclusive

    # Diagnostics (M09)
    max_diagnostic_side: int = 1600  # Caps 16MP+ FFT/ELA CPU latency while preserving visual detail
    ela_quality: int = 90
    ela_scale: float = 15.0
    min_face_pixels: int = 1024
    min_bg_pixels: int = 4096
    min_bg_ratio: float = 0.10

    # Ensemble & decision engine parameters (M08 / M10 / M18)
    enabled_plugins: List[str] = field(
        default_factory=lambda: ["swinv2_detector", "commfor_frontier", "siglip2_3class"]
    )
    min_required_models_ok: int = 2
    temperature: float = 1.05
    view_weights: Dict[str, float] = field(
        default_factory=lambda: {"full": 0.50, "mirror": 0.20, "face": 0.30}
    )
    ai_weight: float = 0.92
    diagnostic_weight: float = 0.08
    cutoff_low: float = 0.40
    cutoff_high: float = 0.75
    disagreement_threshold: float = 0.30

    def resolved_cache_dir(self) -> Optional[Path]:
        if not self.cache_dir:
            return None
        p = Path(self.cache_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p
