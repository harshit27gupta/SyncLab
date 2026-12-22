"""Repeat schedule and per-trial report persistence for the pinned app adapter."""

import json
from collections import Counter
from pathlib import Path


def schedule(repeats):
    if not isinstance(repeats, int) or not 1 <= repeats <= 20:
        raise ValueError("Repeat must be between 1 and 20")
    return [(index, mode) for index in range(1, repeats + 1) for mode in ("clean", "fault")]


def persist_trial(root, index, mode, report):
    folder = Path(root) / f"{index:02d}-{mode}"
    folder.mkdir(exist_ok=True)
    data = {**report, "repeat_index": index, "mode": mode}
    path = folder / "report.json"
    path.write_text(json.dumps(data, indent=2) + "\n")
    return {**data, "report_path": str(path.relative_to(root))}


def summarize(trials, planned):
    result = {}
    for mode in ("clean", "fault"):
        rows = [trial for trial in trials if trial.get("mode") == mode]
        verdicts = Counter(trial.get("verdict", "INCONCLUSIVE") for trial in rows)
        result[mode] = {
            "planned": planned,
            "completed": len(rows),
            "pass": verdicts["PASS"],
            "assertion_failed": verdicts["ASSERTION_FAILED"],
            "inconclusive": verdicts["INCONCLUSIVE"],
            "persisted_counts": [r.get("actual_persisted") for r in rows],
        }
    return result
