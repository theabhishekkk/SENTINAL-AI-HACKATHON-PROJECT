"""One rule per question. A strong answer to one question is never diluted by a model that answers another."""
from __future__ import annotations

from typing import Dict, List

from .config import CheckRule, EngineConfig
from .schemas import CheckResult, DecisionResult, ModelPrediction, QualityReport


def run_checks(predictions: List[ModelPrediction], quality: QualityReport, config: EngineConfig) -> List[CheckResult]:
    by_task: Dict[str, List[ModelPrediction]] = {}
    for p in predictions:
        by_task.setdefault(p.task, []).append(p)
    out: List[CheckResult] = []
    for task, rule in config.rules.items():
        group = by_task.get(task, [])
        base = dict(task=task, name=rule.name, question=rule.question, flag_at=rule.flag_at, clear_below=rule.clear_below,
                    limitation=rule.limitation, models=[p.plugin_id for p in group])
        broken = [p for p in group if p.status not in ("ok", "not_applicable") and p.required]
        scores = [p.score for p in group if p.status == "ok" and p.score is not None]
        if broken:
            out.append(CheckResult(**base, finding="failed", score=None,
                                   detail="Could not run: " + ", ".join(f"{p.plugin_id} ({p.status})" for p in broken)))
        elif not group:
            out.append(CheckResult(**base, finding="not_checked", score=None, detail="This check is switched off."))
        elif not scores and any(p.status != "not_applicable" for p in group):
            out.append(CheckResult(**base, finding="not_checked", score=None, detail="This check is switched on, but its model is not installed or could not run on this computer."))
        elif not scores:
            note = quality.face.note if task == "face" and quality.face else "This check does not apply to this photo."
            out.append(CheckResult(**base, finding="not_checked", score=None, detail=note))
        else:
            out.append(_judge(rule, base, group, scores))
    return out


def _judge(rule: CheckRule, base: dict, group: List[ModelPrediction], scores: List[float]) -> CheckResult:
    score = round(max(scores), 4)       # Either model is enough. Averaging them missed more fakes (docs/screening-checks.md)
    finding = "signal" if score >= rule.flag_at else "low" if score < rule.clear_below else "unclear"
    faces = next((p.face_scores for p in group if p.face_scores), [])
    detail = {"signal": f"Value {score:.2f} reached this check's cutoff of {rule.flag_at:.2f}.",
              "low": f"Value {score:.2f} is below {rule.clear_below:.2f}.",
              "unclear": f"Value {score:.2f} is between {rule.clear_below:.2f} and {rule.flag_at:.2f}."}[finding]
    if len(scores) > 1:
        detail += " Its models gave " + " and ".join(f"{s:.2f}" for s in scores) + "."
    if len(faces) > 1:
        worst = max(range(len(faces)), key=faces.__getitem__)
        detail += f" Highest on face {worst + 1} of {len(faces)} checked (1 is the largest)."
    return CheckResult(**base, finding=finding, score=score, detail=detail, face_scores=faces)


def decide(predictions: List[ModelPrediction], quality: QualityReport, config: EngineConfig) -> DecisionResult:
    """
    1. A required model failed: technical failure, never an outcome.
    2. Heavy compression, or a photo too poor to judge: Inconclusive (proposal slide 4). The reason says if a check still
       gave a signal, so it is not hidden.
    3. Any check with a signal: Flag for Review. One is enough.
    4. An unclear check: Inconclusive.
    5. Every check that applies is low: No Strong Signal, with a list of what was not checked.
    """
    notes = list(quality.limitations)
    checks = run_checks(predictions, quality, config)
    failed = [c for c in checks if c.finding == "failed"]
    if failed:
        invalid = any(p.status == "invalid_labels" for p in predictions)
        return DecisionResult("TECHNICAL_FAILURE", not invalid, None,
                              "Analysis incomplete: " + "; ".join(f"{c.name}: {c.detail}" for c in failed),
                              uncertainty_notes=notes, checks=checks)
    ran = [c for c in checks if c.score is not None]
    if not ran:
        return DecisionResult("TECHNICAL_FAILURE", True, None, "Analysis incomplete: no check could run.",
                              uncertainty_notes=notes, checks=checks)
    signals = [c for c in ran if c.finding == "signal"]
    unclear = [c for c in ran if c.finding == "unclear"]
    # How far each check got towards its own cutoff. This only picks which check to name; it is not a score.
    top = max(signals or unclear or ran, key=lambda c: c.score / c.flag_at)
    skipped = [c.name for c in checks if c.finding == "not_checked"]
    face = quality.face
    if face and face.checked_boxes and face.face_count > len(face.checked_boxes):
        skipped.insert(0, f"{face.face_count - len(face.checked_boxes)} of {face.face_count} faces (too small or too many)")
    if skipped:
        notes.append("Not checked: " + ", ".join(skipped) + ".")

    def result(outcome: str, reason: str) -> DecisionResult:
        return DecisionResult("COMPLETED", False, outcome, reason, top.task, top.score, notes, checks)

    extra = f" The check \"{top.name}\" still gave a signal ({top.score:.2f})." if signals else ""
    if quality.heavily_compressed and config.heavy_compression_inconclusive:
        return result("Inconclusive", "Heavy compression can mislead every check, so there is no firm result." + extra
                      + " Ask for the original file.")
    if not quality.suitable_for_decisive:
        return result("Inconclusive", "The photo is not good enough for a firm result. "
                      + (quality.limitations[0] if quality.limitations else "") + extra)
    if signals:
        return result("Flag for Review", " ".join(f"{c.name}: signal. {c.detail}" for c in signals))
    if unclear:
        return result("Inconclusive", " ".join(f"{c.name}: unclear. {c.detail}" for c in unclear))
    return result("No Strong Signal", f"Low signal in every check that ran: {', '.join(c.name for c in ran)}. "
                  + (f"Not checked: {', '.join(skipped)}. " if skipped else "")
                  + "This is a triage indicator, not verified authenticity.")
