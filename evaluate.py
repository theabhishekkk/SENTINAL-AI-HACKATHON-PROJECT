"""Compare the ensemble and the single ViT baseline on a labelled local manifest."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from screening import HIGH, LOW, MODEL_SPECS, ModelEngine, screen


def record(summary, outcome, label, seconds):
    if outcome == "Inconclusive":
        summary["counts"]["inconclusive"] += 1
    elif outcome == "Flag for review":
        summary["counts"]["correct_flags" if label == "positive" else "false_alarms"] += 1
    else:
        summary["counts"]["misses" if label == "positive" else "correct_low_signal"] += 1
    summary["seconds"].append(seconds)


def evaluate(manifest, low, high):
    configs = {name: {"counts": Counter(), "seconds": []} for name in ("ensemble", "dima806_baseline")}
    groups = Counter()
    cases = []
    engine = ModelEngine()
    with manifest.open(newline="", encoding="utf-8") as source:
        rows = csv.DictReader(source)
        if not {"path", "label", "group"}.issubset(rows.fieldnames or ()):
            raise ValueError("The manifest must include path, label, and group columns.")
        for row in rows:
            label = row["label"].strip()
            if label not in {"positive", "negative"}:
                raise ValueError(f"Line {rows.line_num}: expected positive or negative as the label.")
            image = manifest.parent / row["path"]
            report, _ = screen(image.read_bytes(), engine, low, high)
            if any(model["score"] is None for model in report["models"]):
                missing = [model["model"] for model in report["models"] if model["score"] is None]
                raise ValueError(f"Model inference failed for {image.name}: {', '.join(missing)}")
            baseline = next(model for model in report["models"] if model["model"] == MODEL_SPECS[0][0])
            baseline_outcome = ("Flag for review" if baseline["score"] >= high else
                                "No strong signal" if baseline["score"] <= low else "Inconclusive")
            record(configs["ensemble"], report["outcome"], label, report["elapsed_seconds"])
            record(configs["dima806_baseline"], baseline_outcome, label, baseline["seconds"])
            groups[row["group"]] += 1
            cases.append({"path": row["path"], "group": row["group"], "label": label,
                          "ensemble": report["outcome"], "baseline": baseline_outcome,
                          "scan_seconds": report["elapsed_seconds"], "baseline_model_seconds": baseline["seconds"]})
    if not cases:
        raise ValueError("The manifest contains no labelled images.")
    totals = {
        name: {"counts": {key: summary["counts"][key] for key in
                          ("correct_flags", "false_alarms", "misses", "inconclusive", "correct_low_signal")},
               "mean_seconds": round(mean(summary["seconds"]), 4)}
        for name, summary in configs.items()
    }
    return {"cutoffs": [low, high], "images": len(cases), "groups": groups, "totals": totals, "cases": cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--low", type=float, default=LOW)
    parser.add_argument("--high", type=float, default=HIGH)
    args = parser.parse_args()
    if not 0 < args.low < 0.5 < args.high < 1:
        parser.error("Cutoffs must satisfy 0 < low < 0.5 < high < 1.")
    try:
        print(json.dumps(evaluate(args.manifest, args.low, args.high), indent=2, allow_nan=False))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
