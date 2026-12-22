"""Render CI results and validate the exact synthetic evidence before publication."""

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import zlib
from pathlib import Path

APK_SHA = "4e260f299c791548256b3ad9cc6631d9c7dea6c0b6b6ad388e6bb16f27d8ac24"
SENSITIVE = re.compile(
    r"memos_pat_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|-----BEGIN.*PRIVATE KEY|"
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|UnifyApps|Snapmint",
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


def validate(source, required=10):
    """Return a manifest of exactly the synthetic public evidence files."""
    report = read_report(source / "report.json")
    if (
        report.get("status") != "COMPLETE"
        or report.get("apk_sha256") != APK_SHA
        or report.get("app") != "Moe Memos 2.2.0"
        or report.get("server") != "Memos 26.11.3"
        or report.get("coverage", {}).get("ui_trials") != required * 2
    ):
        raise ValueError("Expected a complete pinned Android test report")
    trials = report["trials"]
    expected = {(index, mode) for index in range(1, required + 1) for mode in ("clean", "fault")}
    seen = set()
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
        if (
            individual.get("verdict") not in VERDICTS
            or individual.get("single_ui_post") is not True
        ):
            raise ValueError("Invalid trial evidence")
        if report.get("schema_version") == "1.4":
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
        if individual.get("ui_observations", {}).get("note_text_visible") is not True:
            raise ValueError("Screenshot does not have verified synthetic note visibility")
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
        raise ValueError("Expected all clean and fault repetitions")
    actual = {file.relative_to(source) for file in source.rglob("*") if file.is_file()}
    if actual != set(files):
        raise ValueError("Unexpected files in artifact; refuses to publish")
    return files


def publish(source, destination):
    files = validate(source)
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
    parser.add_argument("action", choices=["summary", "publish"])
    parser.add_argument("source", type=Path)
    parser.add_argument("--destination", type=Path)
    args = parser.parse_args()
    if args.action == "summary":
        file = args.source / "report.json"
        report = read_report(file) if file.exists() else None
        print(summary(report))
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
                out.write(summary(report))
    else:
        if args.destination is None:
            parser.error("--destination required")
        publish(args.source, args.destination)
