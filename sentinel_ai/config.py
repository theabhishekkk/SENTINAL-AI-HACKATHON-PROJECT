from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


MODEL_CACHE = Path(__file__).resolve().parents[1] / ".models" / "plugin"


@dataclass(frozen=True)
class PluginSpec:
    plugin_id: str
    hf_model_id: str
    required: bool = True
    enabled_by_default: bool = True
    backend: str = "hf"  # "hf" (transformers, comparison only) or one of the onnx_* backends
    onnx_filename: Optional[str] = None
    task: str = "origin"  # Which question it answers: "origin" (whole photo), "face" (each face) or "edit" (areas)
    revision: Optional[str] = None  # Pinned Hugging Face commit
    positive_labels: tuple[str, ...] = (
        "fake", "deepfake", "ai", "ai_generated", "ai-generated",
        "artificial", "generated", "synthetic", "spoof", "manipulated",
    )
    negative_labels: tuple[str, ...] = (
        "real", "human", "hum", "authentic", "realism", "genuine",
    )


DEFAULT_MODEL_REGISTRY: Dict[str, PluginSpec] = {
    # Question 1: was the whole photo made by AI? Two detectors do the same job, so their answers can be compared.
    "smaug_origin": PluginSpec(
        plugin_id="smaug_origin",
        hf_model_id="abacusai/Smaug-AI-Image-Detector",
        revision="c7c95951e04a87b884a4ad479401b1128c3903bd",
        backend="onnx_smaug",
        onnx_filename="smaug_int8.onnx",
        task="origin",
    ),
    "commfor_frontier": PluginSpec(
        plugin_id="commfor_frontier",
        hf_model_id="Thermostatic/community-forensics-frontier-detector-2026-08",
        revision="16db135220b318d811b207db576d90368980b595",
        backend="onnx_commfor",
        onnx_filename="community_forensics_frontier_fp16.onnx",
        task="origin",
    ),
    # Question 2: was a face swapped or altered? Runs on every suitable face, never on the whole photo.
    "gend_face": PluginSpec(
        plugin_id="gend_face",
        hf_model_id="yermandy/GenD_CLIP_L_14",
        revision="891ce014a0308386c4d7d25b3dcf436a22db5504",
        backend="onnx_gend",
        onnx_filename="gend_w8.onnx",
        task="face",
    ),
    # Question 3: was an area edited? TruFor, (c) GRIP-UNINA, is for non-profit use only and is not in this
    # repo: see tools/convert_trufor.py. For other uses, switch it off (SENTINEL_TRUFOR=0 in run_local.py).
    "trufor_edit": PluginSpec(
        plugin_id="trufor_edit",
        hf_model_id="grip-unina/TruFor",
        backend="onnx_trufor",
        onnx_filename="trufor.onnx",
        task="edit",
        required=False,
        enabled_by_default=True,
    ),
    # Kept for comparison only (evaluate.py). They gave no usable signal in the audit and no longer vote.
    "swinv2_detector": PluginSpec(
        plugin_id="swinv2_detector",
        hf_model_id="haywoodsloan/ai-image-detector-deploy",
        revision="4ae1822603cb1ec980c217cfde1ef1b8e0477a16",
        required=False,
        enabled_by_default=False,
    ),
    "siglip2_3class": PluginSpec(
        plugin_id="siglip2_3class",
        hf_model_id="prithivMLmods/AI-vs-Deepfake-vs-Real-Siglip2",
        revision="4b0c6081b9c9d890cf0251d7a5e736adc10f2d49",
        required=False,
        enabled_by_default=False,
    ),
    "vit_deepfake_v2": PluginSpec(
        plugin_id="vit_deepfake_v2",
        hf_model_id="prithivMLmods/Deep-Fake-Detector-v2-Model",
        revision="3a99ae26f52c7ac7c3a53103b6cf3a8b617f7093",
        required=False,
        enabled_by_default=False,
        backend="hf",
    ),
    # The proposal's single-model baseline: evaluate.py --baseline
    "dima806_baseline": PluginSpec(
        plugin_id="dima806_baseline",
        hf_model_id="dima806/deepfake_vs_real_image_detection",
        revision="29e4cf9efc543845610045f6ba7e88e5cf9d9301",
        required=False,
        enabled_by_default=False,
        backend="hf",
    ),
}


@dataclass(frozen=True)
class CheckRule:
    """One question the engine answers, with its own cutoffs. Checks are never averaged with each other."""
    task: str
    name: str
    question: str
    flag_at: float       # at or above: a signal, enough on its own to flag the photo
    clear_below: float   # below: low signal; in between: unclear
    limitation: str


CHECK_RULES: Dict[str, CheckRule] = {rule.task: rule for rule in (
    CheckRule("origin", "AI-made photo", "Was the whole photo made by AI?", 0.90, 0.50,
              "New AI tools can be missed, and it does not look for small edits."),
    CheckRule("face", "Face swap", "Was a face swapped or altered?", 0.80, 0.65,
              "Trained on face swaps from videos. Filters, make-up and low quality can mislead it."),
    CheckRule("edit", "Edited area", "Was an area added, removed or repainted?", 0.90, 0.70,
              "Forwarding and resizing hide edits, so a low value does not show that nothing was changed."),
)}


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
    max_megapixels: float = 64.0         # 48 and 50 MP phone photos; the working copy is made smaller (quality.py)
    max_frames: int = 1

    # Image quality & face suitability thresholds (M07)
    min_width: int = 128
    min_height: int = 128
    min_face_size_px: int = 96      # Smaller real faces caused most of the face check's false alarms in practice
    blur_laplacian_low: float = 40.0
    brightness_low: float = 35.0
    brightness_high: float = 230.0
    contrast_low: float = 18.0
    recompression_bpp_low: float = 0.65
    heavy_compression_inconclusive: bool = True  # Proposal slide 4 and task 1.16

    # Diagnostics (M09)
    max_diagnostic_side: int = 1600  # Caps 16MP+ FFT/ELA CPU latency while preserving visual detail
    ela_quality: int = 90
    ela_scale: float = 15.0
    min_face_pixels: int = 1024
    min_bg_pixels: int = 4096
    min_bg_ratio: float = 0.10

    # Checks. This list is the only switch, and it is saved with every result. A listed model that is missing says so.
    enabled_plugins: List[str] = field(
        default_factory=lambda: ["smaug_origin", "commfor_frontier", "gend_face", "trufor_edit"])
    rules: Dict[str, CheckRule] = field(default_factory=lambda: dict(CHECK_RULES))
    max_faces: int = 5          # Largest first, to keep the time per photo bounded
    threads: int = 0            # 0 lets ONNX Runtime choose

    def resolved_cache_dir(self) -> Optional[Path]:
        if not self.cache_dir:
            return None
        p = Path(self.cache_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p
