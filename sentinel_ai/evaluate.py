from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional

from PIL import Image, ImageOps

from sentinel_ai import EngineConfig, SentinelEngine


def run_eval(rows: List[Dict[str, str]], label: str, cfg: Optional[EngineConfig] = None,
             engine: Optional[SentinelEngine] = None) -> Dict[str, object]:
    engine = engine or SentinelEngine(cfg)
    stats = defaultdict(lambda: {
        "n": 0, "correct_flags": 0, "false_alarms": 0,
        "misses": 0, "correct_clears": 0, "inconclusive": 0, "tech_failures": 0,
    })
    total_time = 0.0

    for row in rows:
        res = engine.analyze(row["path"])
        total_time += res.scan_time_sec
        g = stats[row["group"]]
        g["n"] += 1
        gt = row["ground_truth"].strip().lower()

        if res.status != "COMPLETED":
            g["tech_failures"] += 1
        elif res.outcome == "Inconclusive":
            g["inconclusive"] += 1
        elif res.outcome == "Flag for Review":
            if gt == "fake":
                g["correct_flags"] += 1
            else:
                g["false_alarms"] += 1
        elif res.outcome == "No Strong Signal":
            if gt == "fake":
                g["misses"] += 1
            else:
                g["correct_clears"] += 1

    tp = sum(v["correct_flags"] for v in stats.values())
    fp = sum(v["false_alarms"] for v in stats.values())
    fn = sum(v["misses"] for v in stats.values())
    tn = sum(v["correct_clears"] for v in stats.values())
    inc = sum(v["inconclusive"] for v in stats.values())
    fail = sum(v["tech_failures"] for v in stats.values())
    total = len(rows)
    decisive = tp + fp + fn + tn

    precision = round(tp / (tp + fp), 4) if (tp + fp) else None
    recall = round(tp / (tp + fn), 4) if (tp + fn) else None
    f1 = (
        round(2 * precision * recall / (precision + recall), 4)
        if (precision and recall and (precision + recall) > 0)
        else None
    )

    return {
        "run_label": label,
        "total_images": total,
        "decision_coverage": round(decisive / total, 4) if total else 0.0,
        "decisive_precision": precision,
        "decisive_recall": recall,
        "decisive_f1": f1,
        "inconclusive_count": inc,
        "technical_failure_count": fail,
        "avg_scan_time_sec": round(total_time / total, 3) if total else 0.0,
        "false_alarm_range_95": error_range(fp, fp + tn),
        "miss_range_95": error_range(fn, fn + tp),
        "too_small_to_rely_on": min(fp + tn, fn + tp) < MIN_PER_CLASS,
        "note": "Ranges count only photos that got a firm result. Copies of one photo are not independent photos.",
        "by_group": dict(stats),
    }


MIN_PER_CLASS = 50            # below this, the error rates are too rough to set cutoffs from


def error_range(errors: int, total: int) -> List[float] | None:
    """95% Wilson range for an error rate, so that 0 errors in 5 photos does not read as 0%."""
    if not total:
        return None
    z, p = 1.96, errors / total
    centre, half = p + z * z / (2 * total), z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    return [round(max(0.0, (centre - half) / (1 + z * z / total)), 3), round(min(1.0, (centre + half) / (1 + z * z / total)), 3)]


def make_variants(rows: List[Dict[str, str]], folder: str | Path) -> List[Dict[str, str]]:
    """Add a messaging-app style copy and a screenshot style copy of each photo, as separate groups. They imitate
    resizing and resaving; real copies sent through the apps are a better test."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    added = []
    for n, row in enumerate(rows):
        with Image.open(row["path"]) as source:
            photo = ImageOps.exif_transpose(source).convert("RGB")
        small = photo.copy()
        small.thumbnail((1600, 1600))
        small.save(folder / f"{n:04d}_messaging.jpg", quality=70)
        shot = photo.copy()
        shot.thumbnail((1080, 1500))
        screen = Image.new("RGB", (1080, 1920), (18, 18, 18))
        screen.paste(shot, ((1080 - shot.width) // 2, (1920 - shot.height) // 2))
        screen.save(folder / f"{n:04d}_screenshot.png")
        added += [{**row, "path": str(folder / f"{n:04d}_{file}"), "group": f"{row['group']}, {name}"}
                  for file, name in (("messaging.jpg", "messaging copy"), ("screenshot.png", "screenshot"))]
    return added


def main() -> None:
    parser = argparse.ArgumentParser(description="Accuracy test on labelled photos. Everything stays on this computer.")
    parser.add_argument("inventory_csv", help="CSV with columns: path,group,ground_truth (ground_truth is real or fake)")
    parser.add_argument("--out", default=".evidence/accuracy.json")
    parser.add_argument("--variants", metavar="FOLDER", help="Also test a messaging-style and a screenshot-style copy, saved in FOLDER")
    parser.add_argument("--baseline", action="store_true", help="Also run the older dima806 model, if it is installed")
    args = parser.parse_args()

    source = Path(args.inventory_csv)
    with source.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    for n, row in enumerate(rows, start=2):
        if not {"path", "group", "ground_truth"} <= row.keys() or (row["ground_truth"] or "").strip().lower() not in ("real", "fake"):
            parser.error(f"line {n}: needs path, group and ground_truth (real or fake)")
        row["path"] = str((source.parent / row["path"]).resolve())
        if not Path(row["path"]).is_file():
            parser.error(f"line {n}: file not found: {row['path']}")
    if args.variants:
        rows += make_variants(rows, args.variants)

    report = {"sentinel_ensemble": run_eval(rows, "sentinel_3model_ensemble", EngineConfig(local_files_only=True))}
    if args.baseline:
        report["baseline_dima806"] = run_eval(rows, "dima806_baseline", EngineConfig(
            enabled_plugins=["dima806_baseline"], min_required_models_ok=1, diagnostic_weight=0.0, ai_weight=1.0,
            require_face_for_decisive=False, local_files_only=True))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"Saved to {args.out}")


if __name__ == "__main__":
    main()
