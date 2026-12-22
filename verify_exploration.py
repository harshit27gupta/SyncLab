"""Verify report evidence independently and export a minimal replay specification."""

import argparse
import collections
import json
import pathlib

from android_explorer import SPEC, Target, candidates, evidence_verdict


def check(report):
    assert report["schema_version"] == "0.2" and not report["partial"] and report["acceptance_met"]
    assert report["assertion_spec"] == SPEC
    trials = report["trials"]
    assert len({t["run_id"] for t in trials}) == len(trials)
    for t in trials:
        plan = tuple(Target(x["method"], x["path"], x["occurrence"]) for x in t["target_plan"])
        reconstructed = evidence_verdict(
            t["host_events"],
            t["device_events"],
            t["rows"],
            plan,
            t["ui_confirmed"],
            t["run_id"],
            SPEC,
        )
        for field, value in reconstructed.items():
            assert t[field] == value, (t["purpose"], field)
        assert t["host_events"][0]["kind"] == "reset_verified"
        if t["purpose"] in ("missing_evidence_control", "unmatched_control"):
            assert t["status"] == "INCONCLUSIVE"
        else:
            assert t["evidence_complete"]
    discovered = [t.as_dict() for t in candidates(trials[0])]
    assert report["candidates"] == discovered
    d = report["discovery"]
    minimal = d["minimal_plan"]
    assert len(minimal) < len(discovered)
    assert all(t in discovered for t in minimal)
    checks = collections.defaultdict(list)
    for t in trials:
        if t["purpose"] == "minimize_replay":
            checks[json.dumps(t["target_plan"], sort_keys=True)].append(t)
    sig = d["combined_failure_signature"]
    for i in range(len(minimal)):
        plan = minimal[:i] + minimal[i + 1 :]
        tested = checks[json.dumps(plan, sort_keys=True)]
        assert len(tested) >= 3 and all(t["evidence_complete"] for t in tested)
        assert not any(t["failure_signature"] == sig for t in tested)
    confirm = [t for t in trials if t["purpose"] == "verify_minimal"]
    assert len(confirm) >= 3 and all(
        t["failure_signature"] == sig and t["target_plan"] == minimal for t in confirm
    )
    fixed = [t for t in trials if t["purpose"] == "verify_fix"]
    assert len(fixed) >= 3 and all(
        t["status"] == "PASSED" and t["target_plan"] == minimal for t in fixed
    )
    return {
        "schema_version": "0.2",
        "kind": "synclab_replay_spec",
        "title": "Minimal duplicate order reproduction",
        "journey": "FreshCart JourneyActivity",
        "faults": minimal,
        "assertions": SPEC,
        "expected_buggy_failure_signature": sig,
        "expected_fixed_status": "PASSED",
        "observed_reproduction": {"failures": len(confirm), "trials": len(confirm)},
        "observed_fixed": {"passes": len(fixed), "trials": len(fixed)},
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=pathlib.Path)
    p.add_argument("--out", type=pathlib.Path, default=pathlib.Path("minimal-replay.json"))
    args = p.parse_args()
    spec = check(json.loads(args.report.read_text()))
    args.out.write_text(json.dumps(spec, indent=2) + "\n")
    print(
        "Verified all recorded verdicts, trace discovery, 1-minimal deletion test, and opposed build outcomes."
    )
