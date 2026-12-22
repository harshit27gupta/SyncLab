"""Render CI results and validate the exact synthetic evidence before publication."""

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import struct
import zlib
from pathlib import Path

from repeats import summarize

APK_SHA = "4e260f299c791548256b3ad9cc6631d9c7dea6c0b6b6ad388e6bb16f27d8ac24"
SENSITIVE = re.compile(
    r"memos_pat_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|-----BEGIN.*PRIVATE KEY|"
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    re.IGNORECASE,
)
VERDICTS = ("PASS", "ASSERTION_FAILED", "INCONCLUSIVE")


def read_report(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 8_000_000:
        raise ValueError("Missing, unsafe or oversized report")
    raw = path.read_text()
    if SENSITIVE.search(raw):
        raise ValueError("Potential sensitive value detected; evidence not published")
    return json.loads(raw)


def summary(report):
    lines = [
        "# SyncLab · Moe Memos independent Android test",
        "",
        "A green workflow tick means the harness completed; it does **not** mean no bug was found.",
        "",
    ]
    if report is None:
        return "\n".join(lines + ["**INCONCLUSIVE:** no report generated."]) + "\n"
    status = report.get("status", "INCONCLUSIVE")
    if status not in {"COMPLETE", "INCONCLUSIVE"}:
        status = "INCONCLUSIVE"
    lines.extend(
        [
            f"**Execution status:** {status}",
            "",
            "| Scenario | Completed | Pass | Assertion failed | Inconclusive |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    trials = report.get("trials", [])
    for mode in ("clean", "fault"):
        rows = [row for row in trials if row.get("mode") == mode]
        counts = [sum(row.get("verdict") == v for row in rows) for v in VERDICTS]
        lines.append(f"| {mode.title()} | {len(rows)} | {counts[0]} | {counts[1]} | {counts[2]} |")
    findings = sum(row.get("verdict") == "ASSERTION_FAILED" for row in trials)
    lines.append("")
    if findings:
        lines.append(
            f"**{findings} assertion failure(s) observed.** Review the original per-trial JSON and screenshots."
        )
    else:
        lines.append(
            "No assertion failures observed in completed trials. This does not establish absence of bugs."
        )
    lines.extend(
        [
            "",
            "Observation window and independent backend counts are recorded in the evidence.",
            "No scripted retry is counted as Android evidence.",
        ]
    )
    return "\n".join(lines) + "\n"


def validate_png(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Screenshot is not PNG")
    offset = 8
    seen = []
    while offset + 12 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 12 + size
        if end > len(data):
            raise ValueError("Truncated PNG")
        chunk = data[offset + 8 : offset + 8 + size]
        checksum = struct.unpack_from(">I", data, offset + 8 + size)[0]
        if zlib.crc32(kind + chunk) != checksum:
            raise ValueError("PNG chunk checksum invalid")
        if kind in {b"tEXt", b"zTXt", b"iTXt", b"eXIf"}:
            raise ValueError("Unexpected textual or EXIF screenshot metadata")
        if kind == b"IHDR":
            if size != 13:
                raise ValueError("Invalid PNG dimensions")
            width, height = struct.unpack_from(">II", chunk)
            if not (1 <= width <= 4096 and 1 <= height <= 4096):
                raise ValueError("Screenshot dimensions invalid")
        seen.append(kind)
        offset = end
        if kind == b"IEND":
            break
    if (
        not seen
        or seen[0] != b"IHDR"
        or seen[-1] != b"IEND"
        or b"IDAT" not in seen
        or offset != len(data)
    ):
        raise ValueError("Incomplete PNG")


KNOWN_SCHEMAS = {"1.2", "1.3", "1.4", "1.5"}
SUITES = {("clean", "fault"), ("fault",)}


def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def derive_verdict(trial, requested_seconds, version="1.4"):
    """Recompute from the recorded independent state and fault trace, not the label."""
    events = trial.get("events")
    timeline = trial.get("timeline")
    mode = trial.get("mode")
    if not isinstance(events, list) or not events or not isinstance(timeline, list) or not timeline:
        raise ValueError("Missing events or independent server timeline")
    if type(trial.get("before_persisted")) is not int or trial["before_persisted"] != 0:
        raise ValueError("Expected zero matching notes before the trial")
    if type(trial.get("expected_persisted")) is not int or trial["expected_persisted"] != 1:
        raise ValueError("Expected one persisted note")
    previous_ms = -1
    for seq, event in enumerate(events, 1):
        if (
            not isinstance(event, dict)
            or type(event.get("seq")) is not int
            or event["seq"] != seq
            or not finite_number(event.get("elapsed_ms"))
            or event["elapsed_ms"] < previous_ms
            or not isinstance(event.get("method"), str)
            or not isinstance(event.get("path"), str)
            or type(event.get("upstream_status")) is not int
            or not 100 <= event["upstream_status"] <= 599
            or not isinstance(event.get("request_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", event["request_sha256"])
            or event.get("action") not in {"forwarded", "withheld_2xx"}
        ):
            raise ValueError("Missing or inconsistent network event")
        previous_ms = event["elapsed_ms"]
    mutations = [
        e
        for e in events
        if e["method"] == "POST" and e["path"] == "/api/memos" and 200 <= e["upstream_status"] < 300
    ]
    creates = [e for e in events if e["method"] == "POST" and e["path"] == "/api/memos"]
    if len({e["request_sha256"] for e in creates}) > 1:
        raise ValueError("Create POST body hashes differ")
    withheld = [e for e in events if e["action"] == "withheld_2xx"]
    fired = trial.get("fault_fired")
    if type(fired) is not bool:
        raise ValueError("Missing fault-fired observation")
    if mode == "fault":
        if trial.get("fault_spec") != {"method": "POST", "path": "/api/memos", "occurrence": 1}:
            raise ValueError("Unexpected fault specification")
        if not fired or not mutations or withheld != [mutations[0]]:
            raise ValueError("Requested fault not proven by trace")
    elif mode == "clean":
        if fired or withheld or trial.get("fault_spec") is not None:
            raise ValueError("Clean trial contains a fault")
    else:
        raise ValueError("Unknown trial mode")

    previous_seconds = -1
    for sample in timeline:
        if not isinstance(sample, dict):
            raise ValueError("Invalid server sample")
        ids = sample.get("distinct_record_ids")
        elapsed = sample.get("elapsed_seconds")
        if (
            not isinstance(ids, list)
            or any(
                not isinstance(record_id, str)
                or not re.fullmatch(r"memos/[A-Za-z0-9_-]+", record_id)
                for record_id in ids
            )
            or len(set(ids)) != len(ids)
            or type(sample.get("persisted")) is not int
            or sample["persisted"] != len(ids)
            or not finite_number(elapsed)
            or elapsed <= previous_seconds
        ):
            raise ValueError("Missing or inconsistent independent server IDs/count")
        if len(ids) > len(mutations):
            raise ValueError("More persisted notes than successful create POSTs")
        previous_seconds = elapsed
    final = len(timeline[-1]["distinct_record_ids"])
    if type(trial.get("actual_persisted")) is not int or trial["actual_persisted"] != final:
        raise ValueError("Final server IDs disagree with reported count")
    if (
        not finite_number(trial.get("observation_seconds"))
        or trial["observation_seconds"] != previous_seconds
        or previous_seconds < requested_seconds
    ):
        raise ValueError("Incomplete observation window")
    if version == "1.5":
        expected_samples = (requested_seconds + 1) // 2 + 1
        if (
            trial.get("observation_complete") is not True
            or trial.get("proxy_drained") is not True
            or type(trial.get("unresolved_requests")) is not int
            or trial["unresolved_requests"] != 0
            or trial.get("clock_origin") != "proxy_trace_monotonic"
            or not isinstance(trial.get("errors"), list)
            or len(timeline) != expected_samples
            or any(sample.get("sample_kind") != "interval" for sample in timeline[:-1])
            or timeline[-1].get("sample_kind") != "final_after_drain"
        ):
            raise ValueError("Incomplete observation, drain, or unexpected server sample count")
        stamps = [sample.get("elapsed_ms") for sample in timeline]
        if (
            any(not finite_number(stamp) or stamp < 0 for stamp in stamps)
            or stamps != sorted(stamps)
            or stamps[-1] < previous_ms
        ):
            raise ValueError(
                "Final server sample must follow drained network events on the shared clock"
            )
        actions = trial.get("ui_actions")
        if (
            not isinstance(actions, list)
            or not actions
            or any(
                not isinstance(action, dict)
                or not finite_number(action.get("elapsed_ms"))
                or action["elapsed_ms"] < 0
                for action in actions
            )
        ):
            raise ValueError("Missing UI timestamps on shared clock")
        action_stamps = [action["elapsed_ms"] for action in actions]
        if action_stamps != sorted(action_stamps) or action_stamps[-1] > stamps[-1]:
            raise ValueError("UI actions inconsistent with shared clock")
    if not mutations:
        return "INCONCLUSIVE"
    if final != 1:
        return "ASSERTION_FAILED"
    if trial.get("ui_observations", {}).get("note_text_visible") is not True:
        return "INCONCLUSIVE"
    if trial.get("ui_observations", {}).get("app_foreground") is not True:
        return "INCONCLUSIVE"
    if version == "1.5" and trial["errors"]:
        return "INCONCLUSIVE"
    return "PASS"


def validate(source, required=10, expected_modes=None, expected_run_id=None, expected_commit=None):
    """Return exactly the validated synthetic files, including explicit fault-only suites."""
    report = read_report(source / "report.json")
    version = report.get("schema_version")
    if version not in KNOWN_SCHEMAS:
        raise ValueError("Unknown or missing report schema version")
    raw_modes = report.get("modes", ["clean", "fault"] if version == "1.2" else None)
    if not isinstance(raw_modes, list) or tuple(raw_modes) not in SUITES:
        raise ValueError("Unknown or missing suite modes")
    modes = tuple(raw_modes)
    if expected_modes is not None and modes != tuple(expected_modes):
        raise ValueError("Suite modes do not match requested workflow")
    runner = report.get("runner")
    if not isinstance(runner, dict) or runner.get("emulator_managed_by_synclab") is not True:
        raise ValueError("Missing runner provenance")
    commit = runner.get("commit")
    if version != "1.2" and (
        not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit)
    ):
        raise ValueError("Missing source commit")
    if expected_run_id is not None or expected_commit is not None:
        if (
            expected_run_id is None
            or expected_commit is None
            or runner.get("github_run_id") != str(expected_run_id)
            or commit != expected_commit
            or version not in {"1.4", "1.5"}
        ):
            raise ValueError("Report provenance does not match workflow run and tested commit")
    planned = required * len(modes)
    requested = report.get("observation_seconds_requested")
    expected = {(index, mode) for index in range(1, required + 1) for mode in modes}
    coverage = report.get("coverage", {})
    if (
        report.get("status") != "COMPLETE"
        or report.get("apk_sha256") != APK_SHA
        or report.get("app") != "Moe Memos 2.2.0"
        or report.get("server") != "Memos 26.11.3"
        or report.get("repeat_count_per_mode") != required
        or coverage.get("planned") != planned
        or coverage.get("ui_trials") != planned
        or sorted(coverage.get("completed", [])) != sorted(f"{i:02d}-{m}" for i, m in expected)
        or type(requested) is not int
        or not 10 <= requested <= 120
    ):
        raise ValueError("Expected a complete pinned Android test report")
    trials = report.get("trials")
    if not isinstance(trials, list):
        raise ValueError("Missing trial reports")
    seen = set()
    seen_ids, seen_notes, seen_hashes = set(), set(), set()
    files = [Path("report.json")]
    for trial in trials:
        mode, index = trial.get("mode"), trial.get("repeat_index")
        key = (index, mode)
        if key not in expected or key in seen:
            raise ValueError("Duplicate or unexpected trial")
        seen.add(key)
        folder = Path(f"{index:02d}-{mode}")
        path = folder / "report.json"
        if trial.get("report_path") != path.as_posix():
            raise ValueError("Unexpected report path")
        individual = read_report(source / path)
        if individual != {k: v for k, v in trial.items() if k != "report_path"}:
            raise ValueError("Aggregate and individual report disagree")
        computed = derive_verdict(individual, requested, version)
        if individual.get("verdict") != computed:
            raise ValueError("Reported verdict disagrees with recorded evidence")
        if computed == "INCONCLUSIVE" or individual.get("single_ui_post") is not True:
            raise ValueError("Inconclusive trial cannot belong to a complete suite")
        if version != "1.2" and individual.get("source_commit") != commit:
            raise ValueError("Individual source commit differs from runner")
        if version in {"1.4", "1.5"}:
            actions = individual.get("ui_actions")
            commit = report.get("runner", {}).get("commit", "")
            if (
                not isinstance(actions, list)
                or not all(isinstance(event, dict) for event in actions)
                or sum(
                    event.get("action") == "tap" and event.get("label") == "Post"
                    for event in actions
                )
                != 1
                or individual.get("ui_post_taps") != 1
                or individual.get("ui_observations", {}).get("app_foreground") is not True
                or not re.fullmatch(r"[0-9a-f]{40}", commit)
                or individual.get("source_commit") != commit
            ):
                raise ValueError("Measured UI or source provenance evidence is missing")
        if not re.fullmatch(rf"SyncLab-{mode}-[0-9a-f]{{16}}", individual.get("note", "")):
            raise ValueError("Only synthetic test note markers can be published")
        if (
            individual.get("ui_observations", {}).get("note_text_visible") is not True
            or individual.get("ui_observations", {}).get("app_foreground") is not True
        ):
            raise ValueError("Screenshot does not have verified synthetic note visibility")
        trial_ids = {
            record_id
            for sample in individual["timeline"]
            for record_id in sample["distinct_record_ids"]
        }
        marker = individual["note"]
        digest = individual.get("evidence_sha256")
        if seen_ids & trial_ids:
            raise ValueError("Repeated server ID across trials")
        if marker in seen_notes:
            raise ValueError("Repeated note marker across trials")
        if digest in seen_hashes:
            raise ValueError("Repeated screenshot hash across trials")
        seen_ids.update(trial_ids)
        seen_notes.add(marker)
        seen_hashes.add(digest)
        evidence = folder / f"{mode}-after.png"
        if individual.get("evidence") != evidence.name:
            raise ValueError("Unexpected screenshot path")
        png = source / evidence
        if png.is_symlink() or not png.is_file() or png.stat().st_size > 10_000_000:
            raise ValueError("Unsafe screenshot")
        data = png.read_bytes()
        if not data.startswith(b"\x89PNG\r\n\x1a\n") or hashlib.sha256(
            data
        ).hexdigest() != individual.get("evidence_sha256"):
            raise ValueError("Screenshot did not match report digest")
        validate_png(data)
        files.extend([path, evidence])
    if seen != expected or len(trials) != len(expected):
        raise ValueError("Expected all planned repetitions")
    if report.get("summary") != summarize(trials, required, modes):
        raise ValueError("Aggregate summary disagrees with trial evidence")
    actual = {file.relative_to(source) for file in source.rglob("*") if file.is_file()}
    if actual != set(files):
        raise ValueError("Unexpected files in artifact; refuses to publish")
    return files


def publish(source, destination, **checks):
    files = validate(source, **checks)
    if destination.exists():
        raise ValueError("Evidence destination already exists")
    destination.mkdir(parents=True)
    for relative in files:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / relative, target)
        if target.read_bytes() != (source / relative).read_bytes():
            raise RuntimeError("Evidence copy mismatch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["summary", "validate", "publish"])
    parser.add_argument("source", type=Path)
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--required", type=int, default=10)
    parser.add_argument("--suite", choices=["paired", "fault-only"])
    parser.add_argument("--expected-run-id")
    parser.add_argument("--expected-commit")
    args = parser.parse_args()
    checks = dict(
        required=args.required,
        expected_modes={"paired": ("clean", "fault"), "fault-only": ("fault",)}.get(args.suite),
        expected_run_id=args.expected_run_id,
        expected_commit=args.expected_commit,
    )
    if args.action == "summary":
        file = args.source / "report.json"
        report = read_report(file) if file.exists() else None
        print(summary(report))
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
                out.write(summary(report))
    elif args.action == "validate":
        files = validate(args.source, **checks)
        report = read_report(args.source / "report.json")
        print(
            f"VALID: {args.source.name}, schema {report['schema_version']}, {len(report['trials'])} trials, {len(files)} files"
        )
        print(summary(report))
    else:
        if args.destination is None:
            parser.error("--destination required")
        publish(args.source, args.destination, **checks)
