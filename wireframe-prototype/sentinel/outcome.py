"""P5 Outcome & results: the decision engine (Backend board P5-B, strength from P4-C2).

Weighted ensemble 45/35/20, blended 92% AI and 8% forensic signal. At or below 0.35 is No strong
signal, at or above 0.65 with model agreement is Flag for Review, anything else is Inconclusive.
All weights and cutoffs still need validation on labelled data.
"""
LOW, HIGH = 0.35, 0.65
BLEND_AI, BLEND_FORENSIC = 0.92, 0.08


def decide(observation, low=LOW, high=HIGH):
    """Return (outcome, reason, combined, strength) for one observation dict."""
    models = observation["models"]
    blocking = [l["text"] for l in observation.get("limitations", []) if l.get("blocking")]
    if any(m.get("score") is None for m in models):
        return "Inconclusive", "A required model could not score this image.", None, "weak"
    ensemble = sum(m["score"] * m["weight"] for m in models)
    combined = round(BLEND_AI * ensemble + BLEND_FORENSIC * observation["diagnostics"].get("signal", 0.0), 4)
    if blocking:
        return "Inconclusive", f"Screening limitation: {blocking[0]}.", combined, "weak"
    if len({m["vote"] for m in models}) > 1:
        return "Inconclusive", "The classifiers disagree on whether there is a manipulation signal.", combined, "weak"
    if combined <= low:
        strength = "strong" if combined <= low - 0.10 else "moderate"
        return "No Strong Signal", "The combined signal falls below the screening cutoff.", combined, strength
    if combined >= high:
        strength = "strong" if combined >= high + 0.10 else "moderate"
        return "Flag for Review", "The classifiers agree and the combined signal meets the review cutoff.", combined, strength
    return "Inconclusive", "The combined signal lies between the screening cutoffs.", combined, "weak"


FAILED = ("Inconclusive", "Screening failed for this image, so no conclusion was drawn.", None, "weak")
