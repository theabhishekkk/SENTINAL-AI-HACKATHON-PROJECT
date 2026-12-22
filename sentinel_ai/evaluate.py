import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Dict, List

from sentinel_ai import EngineConfig, SentinelEngine


def run_eval(rows: List[Dict[str, str]], label: str, cfg: EngineConfig) -> Dict[str, object]:
    engine = SentinelEngine(cfg)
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
        elif res.outcome == "Flag for review":
            if gt == "fake":
                g["correct_flags"] += 1
            else:
                g["false_alarms"] += 1
        elif res.outcome == "No strong signal":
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
        "by_group": dict(stats),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="M18 Evaluation: Dima806 baseline vs. Sentinel ensemble.")
    parser.add_argument("inventory_csv", help="CSV with columns: path,group,ground_truth")
    parser.add_argument("--out", default=".evidence/m18_results.json")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()

    with Path(args.inventory_csv).open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    baseline_cfg = EngineConfig(
        enabled_plugins=["dima806_baseline"],
        min_required_models_ok=1,
        diagnostic_weight=0.0,
        ai_weight=1.0,
        require_face_for_decisive=False,
        local_files_only=args.offline,
    )
    ensemble_cfg = EngineConfig(
        enabled_plugins=["swinv2_detector", "commfor_frontier", "siglip2_3class"],
        local_files_only=args.offline,
    )

    report = {
        "baseline_dima806": run_eval(rows, "dima806_baseline", baseline_cfg),
        "sentinel_ensemble": run_eval(rows, "sentinel_3model_ensemble", ensemble_cfg),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Saved M18 benchmark report to {args.out}")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
