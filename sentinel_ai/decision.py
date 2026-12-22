from __future__ import annotations

from typing import List

from .config import EngineConfig
from .schemas import (
    AgreementReport,
    DecisionResult,
    DiagnosticsReport,
    ModelPrediction,
    QualityReport,
)


def evaluate_forensic_integrity(
    predictions: List[ModelPrediction],
    quality: QualityReport,
    diagnostics: DiagnosticsReport,
    config: EngineConfig,
) -> DecisionResult:
    """
    4-stage screening decision engine (M10):
      1. Technical completeness check (hard stop on required/widespread failure)
      2. Image suitability check (missing face / severe quality degradation -> Inconclusive)
      3. Model disagreement check (spread >= threshold -> Inconclusive)
      4. Weighted fusion + cutoffs (No strong signal / Inconclusive / Flag for review)

    Never claims verified authenticity or derives misleading confidence percentages.
    """
    ok_preds = [p for p in predictions if p.status == "ok" and p.views.get("weighted") is not None]
    failed_required = [p for p in predictions if p.required and p.status != "ok"]
    invalid_label_preds = [p for p in predictions if p.status == "invalid_labels"]

    uncertainty_notes: List[str] = list(quality.limitations)
    if not diagnostics.ela_available:
        uncertainty_notes.append("Regional ELA diagnostic score was unavailable; fusion relied on AI signals only.")

    # Stage 1: Technical Completeness (fixes silent 0.0 score bug)
    if invalid_label_preds:
        bad = ", ".join(f"{p.plugin_id} ({p.error})" for p in invalid_label_preds)
        return DecisionResult(
            status="TECHNICAL_FAILURE",
            retryable=False,
            outcome=None,
            screening_score=None,
            ai_ensemble_score=None,
            diagnostic_contribution_used=False,
            primary_reason=f"Screening halted: invalid model label mapping detected in {bad}.",
            uncertainty_notes=uncertainty_notes,
            agreement=AgreementReport("unavailable", None, config.disagreement_threshold, len(ok_preds)),
        )

    if len(ok_preds) < config.min_required_models_ok or failed_required:
        failed_ids = ", ".join(f"{p.plugin_id} ({p.status})" for p in predictions if p.status != "ok")
        return DecisionResult(
            status="TECHNICAL_FAILURE",
            retryable=True,
            outcome=None,
            screening_score=None,
            ai_ensemble_score=None,
            diagnostic_contribution_used=False,
            primary_reason=(
                f"Screening incomplete: required model predictions unavailable ({failed_ids}). "
                "Retry after model recovery."
            ),
            uncertainty_notes=uncertainty_notes,
            agreement=AgreementReport("unavailable", None, config.disagreement_threshold, len(ok_preds)),
        )

    # Compute weighted AI score & model spread
    total_w = sum(p.weight for p in ok_preds)
    scores = [float(p.views["weighted"]) for p in ok_preds]
    ai_score = sum(float(p.views["weighted"]) * p.weight for p in ok_preds) / total_w
    spread = round(max(scores) - min(scores), 4)
    models_disagree = spread >= config.disagreement_threshold
    agreement = AgreementReport(
        status="disagree" if models_disagree else "agree",
        spread=spread,
        threshold=config.disagreement_threshold,
        models_used=len(ok_preds),
    )

    # Compute fused score (only add 8% diagnostic weight if diagnostic measurement is available)
    if diagnostics.ela_available and diagnostics.diagnostic_score is not None:
        fused = (config.ai_weight * ai_score) + (config.diagnostic_weight * diagnostics.diagnostic_score)
        diag_used = True
    else:
        fused = ai_score
        diag_used = False

    screening_score = round(fused * 100.0, 1)

    # Stage 2: Image Suitability Check
    if not quality.suitable_for_decisive:
        reason_detail = quality.limitations[0] if quality.limitations else "Image quality is insufficient."
        return DecisionResult(
            status="COMPLETED",
            retryable=False,
            outcome="Inconclusive",
            screening_score=screening_score,
            ai_ensemble_score=round(ai_score, 4),
            diagnostic_contribution_used=diag_used,
            primary_reason=f"Inconclusive due to image suitability limitation: {reason_detail}",
            uncertainty_notes=uncertainty_notes,
            agreement=agreement,
        )

    # Stage 3: Model Disagreement Check
    if models_disagree:
        uncertainty_notes.append(
            f"Model disagreement spread ({spread:.2f}) reached or exceeded threshold ({config.disagreement_threshold:.2f})."
        )
        return DecisionResult(
            status="COMPLETED",
            retryable=False,
            outcome="Inconclusive",
            screening_score=screening_score,
            ai_ensemble_score=round(ai_score, 4),
            diagnostic_contribution_used=diag_used,
            primary_reason=(
                f"Inconclusive: AI models disagree significantly (spread={spread:.2f}). "
                "Human review or an uncompressed source copy is recommended."
            ),
            uncertainty_notes=uncertainty_notes,
            agreement=agreement,
        )

    # Stage 4: Calibrated Thresholds
    if fused >= config.cutoff_high:
        return DecisionResult(
            status="COMPLETED",
            retryable=False,
            outcome="Flag for review",
            screening_score=screening_score,
            ai_ensemble_score=round(ai_score, 4),
            diagnostic_contribution_used=diag_used,
            primary_reason=(
                f"Flagged for forensic review: fused screening score ({screening_score}/100) "
                f"reached cutoff ({config.cutoff_high * 100:.0f}) with model agreement (spread={spread:.2f})."
            ),
            uncertainty_notes=uncertainty_notes,
            agreement=agreement,
        )

    if fused < config.cutoff_low:
        return DecisionResult(
            status="COMPLETED",
            retryable=False,
            outcome="No strong signal",
            screening_score=screening_score,
            ai_ensemble_score=round(ai_score, 4),
            diagnostic_contribution_used=diag_used,
            primary_reason=(
                f"No strong manipulation signal detected (screening score {screening_score}/100, "
                f"spread={spread:.2f}). This is a triage indicator, not verified authenticity."
            ),
            uncertainty_notes=uncertainty_notes,
            agreement=agreement,
        )

    return DecisionResult(
        status="COMPLETED",
        retryable=False,
        outcome="Inconclusive",
        screening_score=screening_score,
        ai_ensemble_score=round(ai_score, 4),
        diagnostic_contribution_used=diag_used,
        primary_reason=(
            f"Inconclusive: screening score ({screening_score}/100) falls in the uncertain band "
            f"({config.cutoff_low * 100:.0f}–{config.cutoff_high * 100:.0f})."
        ),
        uncertainty_notes=uncertainty_notes,
        agreement=agreement,
    )
