"""Print each image's screening values on the terminal. For reading only: a print problem never affects screening."""
import sys


def number(value, digits=2):
    return "-" if value is None else f"{value:.{digits}f}" if isinstance(value, float) else str(value)


def combined_text(data, combined, thresholds):
    """The simulated engine still gives one combined value from three models."""
    out = [f"Combined value  {number(combined, 4)}  (0 to 1, not a probability)",
           "Cutoffs         " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in thresholds.items() if not isinstance(v, dict)),
           "", "AI MODELS", f"  {'Model':<34}{'Weight':>7}{'Full':>7}{'Face':>7}{'Mirror':>8}{'Value':>8}  Vote"]
    for m in data["models"]:
        v = m["views"]
        out.append(f"  {m['name'][:33]:<34}{number(m['weight']):>7}{number(v.get('Full')):>7}{number(v.get('Face')):>7}"
                   f"{number(v.get('Mirrored')):>8}{number(m['score'], 4):>8}  {m['vote']}")
    return out


def screening_text(label, name, data, checks, outcome, reason, combined, strength, thresholds, simulated=False):
    details, facts = data.get("details", {}), data["diagnostics"]
    quality = details.get("quality") or {}
    checks_run = details.get("checks")
    out = ["", "=" * 78, f"SCREENING RESULT  {label}  {name}" + ("  (SIMULATED)" if simulated else ""), "=" * 78,
           f"Outcome         {outcome}  (strength: {strength})", f"Reason          {reason}"]
    if checks_run:
        out += ["", "AI CHECKS (each has its own cutoffs; never averaged; values are not probabilities)",
                f"  {'Question':<44}{'Value':>8}{'Low <':>8}{'Signal':>8}  Finding"]
        out += [f"  {c['question'][:43]:<44}{number(c['score'], 4):>8}{number(c['clear_below']):>8}{number(c['flag_at']):>8}  {c['finding_text']}"
                for c in checks_run]
        out += ["", "MODELS"] + [f"  {m['name'][:33]:<34}{m['check'][:18]:<20}{number(m['score'], 4):>8}  {m['vote']}" for m in data["models"]]
        out += [f"  Face {f['face']}: {number(f['value'], 4)}  {f['vote']}" for f in details.get("faces", [])]
    else:
        out += combined_text(data, combined, thresholds)
    out += ["", "FORENSIC VALUES (for looking only, not scored)",
            f"  ELA face/background ratio  {number(facts.get('ela_mean'))}",
            f"  Noise residual             {number(facts.get('blur_mismatch'))}"]
    if quality:
        out += ["", "PHOTO QUALITY", f"  Good enough for a firm result  {'yes' if quality['suitable_for_decisive'] else 'NO'}",
                f"  Size {quality['width']} x {quality['height']}   sharpness {number(quality['blur_laplacian'])}   "
                f"brightness {number(quality['brightness_mean'])}   contrast {number(quality['contrast_std'])}   "
                f"bits per pixel {number(quality['bits_per_pixel'])}   faces {quality['face']['face_count']}"]
    limits = [l["text"] for l in data.get("limitations", [])]
    if limits:
        out += ["", "LIMITS"] + [f"  - {text}" for text in limits]
    mark = {"look": "LOOK CLOSER", "info": "recorded", "none": "nothing found", "unknown": "not checked"}
    out += ["", "FILE AND PIXEL CHECKS (they do not change the outcome)"]
    out += [f"  [{mark[f['state']]:<13}] {f['title']}: {f['text']}" for f in checks]
    return "\n".join(out + [f"Scan time {number(data['elapsed_seconds'])} s", "=" * 78, ""])


def show(text):
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(encoding, "replace").decode(encoding), flush=True)


def show_screening(*args, **kw):
    try:
        show(screening_text(*args, **kw))
    except Exception as exc:
        print(f"Could not print the screening values: {type(exc).__name__}", flush=True)
