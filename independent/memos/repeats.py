"""Repeat schedule and per-trial report persistence for the pinned app adapter."""

import json
from collections import Counter
from pathlib import Path


def schedule(repeats, modes=("clean", "fault")):
    if not isinstance(repeats, int) or not 1 <= repeats <= 20:
        raise ValueError("Repeat must be between 1 and 20")
    if not modes or len(set(modes)) != len(modes) or not set(modes) <= {"clean", "fault"}:
        raise ValueError("Invalid trial modes")
    return [(index, mode) for index in range(1, repeats + 1) for mode in modes]


def persist_trial(root, index, mode, report):
    folder = Path(root) / f"{index:02d}-{mode}"
    folder.mkdir(exist_ok=True)
    data = {**report, "repeat_index": index, "mode": mode}
    path = folder / "report.json"
    path.write_text(json.dumps(data, indent=2) + "\n")
    return {**data, "report_path": str(path.relative_to(root))}


def summarize(trials, planned, modes=("clean", "fault")):
    result = {}
    for mode in modes:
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
