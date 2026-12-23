from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Literal, Optional

RunStatus = Literal["COMPLETED", "REJECTED_INPUT", "TECHNICAL_FAILURE"]
ScreeningOutcome = Optional[Literal["No Strong Signal", "Inconclusive", "Flag for Review"]]
ExifStatus = Literal["PRESENT", "MISSING", "UNREADABLE"]
PluginStatus = Literal["ok", "not_applicable", "unavailable", "invalid_labels", "error"]


@dataclass
class IntakeValidation:
    valid: bool
    sha256: Optional[str]
    file_size_bytes: int
    detected_format: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    megapixels: Optional[float] = None
    frame_count: int = 1
    errors: List[str] = field(default_factory=list)


@dataclass
class ExifReport:
    status: ExifStatus
    fields: Dict[str, Any] = field(default_factory=dict)
    gps_redacted: bool = False
    warnings: List[str] = field(default_factory=list)


@dataclass
class FaceDetectionReport:
    detector_used: str
    face_detected: bool
    suitable_face_detected: bool
    face_count: int
    selected_bbox: Optional[List[int]] = None  # [x, y, w, h] on working copy
    face_area_ratio: Optional[float] = None
    multiple_faces: bool = False
    note: str = ""
    checked_boxes: List[List[int]] = field(default_factory=list)


@dataclass
class QualityReport:
    width: int
    height: int
    orientation_corrected: bool
    blur_laplacian: float
    brightness_mean: float
    contrast_std: float
    bits_per_pixel: float
    jpeg_quant_indicator: Optional[str]
    suitable_for_decisive: bool
    heavily_compressed: bool = False
    limitations: List[str] = field(default_factory=list)
    face: Optional[FaceDetectionReport] = None


@dataclass
class ModelPrediction:
    plugin_id: str
    model_version: str
    required: bool
    task: str
    status: PluginStatus
    score: Optional[float] = None       # 0 to 1 on this model's own scale. Not a probability
    face_scores: List[float] = field(default_factory=list)   # Face check only, largest face first
    class_probabilities: Optional[Dict[str, float]] = None
    latency_ms: float = 0.0
    error: Optional[str] = None


@dataclass
class CheckResult:
    """The answer to one question. Checks are reported side by side and never averaged."""
    task: str
    name: str
    question: str
    finding: Literal["signal", "low", "unclear", "not_checked", "failed"]
    score: Optional[float]
    flag_at: float
    clear_below: float
    detail: str
    limitation: str
    models: List[str] = field(default_factory=list)
    face_scores: List[float] = field(default_factory=list)


@dataclass
class DiagnosticsReport:
    ela_available: bool
    ela_face_mean: Optional[float]
    ela_bg_mean: Optional[float]
    ela_face_bg_ratio: Optional[float]
    diagnostic_score: Optional[float]  # 0.0-1.0 when available, else None ("Unavailable")
    blur_residual_std: float
    fft_role: str = "visual_support_only"
    notes: List[str] = field(default_factory=list)
    artifacts: Dict[str, Optional[str]] = field(default_factory=dict)


@dataclass
class DecisionResult:
    status: RunStatus
    retryable: bool
    outcome: ScreeningOutcome
    primary_reason: str
    deciding_check: Optional[str] = None
    screening_score: Optional[float] = None     # The deciding check's own value, 0 to 1
    uncertainty_notes: List[str] = field(default_factory=list)
    checks: List[CheckResult] = field(default_factory=list)


@dataclass
class AnalysisResult:
    status: RunStatus
    retryable: bool
    outcome: ScreeningOutcome
    screening_score: Optional[float]
    primary_reason: str
    uncertainty_notes: List[str]
    scan_time_sec: float
    runtime_location: str
    config_snapshot: Dict[str, Any]
    intake: IntakeValidation
    exif: Optional[ExifReport] = None
    quality: Optional[QualityReport] = None
    models: List[ModelPrediction] = field(default_factory=list)
    checks: List[CheckResult] = field(default_factory=list)
    deciding_check: Optional[str] = None
    diagnostics: Optional[DiagnosticsReport] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
