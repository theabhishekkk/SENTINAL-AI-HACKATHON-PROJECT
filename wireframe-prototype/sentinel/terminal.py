"""Print each image's screening values on the terminal. For reading only: a print problem never affects screening."""
import sys


def number(value, digits=2):
    return "-" if value is None else f"{value:.{digits}f}" if isinstance(value, float) else str(value)


def screening_text(label, name, data, checks, outcome, reason, combined, strength, thresholds, simulated=False):
    details, facts = data.get("details", {}), data["diagnostics"]
    quality, agreement = details.get("quality") or {}, details.get("agreement") or {}
    out = ["", "=" * 78, f"SCREENING RESULT  {label}  {name}" + ("  (SIMULATED)" if simulated else ""), "=" * 78,
           f"Outcome         {outcome}  (strength: {strength})", f"Reason          {reason}",
           f"Combined value  {number(combined, 4)}  (0 to 1, not a probability)",
           "Cutoffs         " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in thresholds.items() if not isinstance(v, dict)),
           "", "AI MODELS", f"  {'Model':<34}{'Weight':>7}{'Full':>7}{'Face':>7}{'Mirror':>8}{'Value':>8}  Vote"]
    for m in data["models"]:
        v = m["views"]
        out.append(f"  {m['name'][:33]:<34}{number(m['weight']):>7}{number(v.get('Full')):>7}{number(v.get('Face')):>7}"
                   f"{number(v.get('Mirrored')):>8}{number(m['score'], 4):>8}  {m['vote']}")
    if agreement:
        out.append(f"  Models {agreement['status']}, spread {number(agreement['spread'])} (limit {number(agreement['threshold'])})")
    for f in details.get("other_faces", []):
        out.append(f"  Face {f['face']} on its own: {number(f['value'], 4)}  {f['vote']}")
    out += ["", "FORENSIC VALUES",
            f"  ELA face/background ratio  {number(facts.get('ela_mean'))}",
            f"  ELA score (0 to 1)         {number(facts.get('signal'), 4)}",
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
