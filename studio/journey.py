"""Bounded, device-specific UI journeys and trace-derived fault candidates."""

import json
import re
import time
import uuid

MAX_STEPS = 40
MAX_DELAY = 5.0
MAX_DURATION = 180


def candidates(events):
    counts = {}
    items = []
    for event in events:
        if (
            event.get("method") not in {"POST", "PUT", "PATCH", "DELETE"}
            or not 200 <= event.get("upstream_status", 0) < 300
        ):
            continue
        key = event["method"], event["path"]
        counts[key] = counts.get(key, 0) + 1
        if counts[key] <= 100:
            items.append({"method": key[0], "path": key[1], "occurrence": counts[key]})
    return items[:100]


class Recorder:
    def __init__(self, app, trace_offset):
        self.app = app
        self.trace_offset = trace_offset
        self.started = self.last = time.monotonic()
        self.steps = []

    def check_limit(self):
        if len(self.steps) >= MAX_STEPS or time.monotonic() - self.started > MAX_DURATION:
            raise RuntimeError("Journey limit reached; stop and save recording")

    def add(self, action, args):
        self.check_limit()
        now = time.monotonic()
        self.steps.append(
            {"action": action, "args": args, "delay": round(min(now - self.last, MAX_DELAY), 2)}
        )
        self.last = now

    def save(self, folder, events):
        if not self.steps:
            raise RuntimeError("Record at least one UI action")
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        ident = uuid.uuid4().hex
        record = {
            "id": ident,
            "app": self.app,
            "steps": self.steps,
            "candidates": candidates(events[self.trace_offset :]),
            "created": time.time(),
        }
        (folder / (ident + ".json")).write_text(json.dumps(record, indent=2))
        return record


def load(folder, ident):
    if not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
        raise ValueError("Invalid journey ID")
    d = json.loads((folder / (ident + ".json")).read_text())
    if not 0 < len(d["steps"]) <= MAX_STEPS:
        raise ValueError("Invalid journey length")
    for step in d["steps"]:
        if (
            step.get("action") not in {"tap", "text", "back"}
            or not 0 <= step.get("delay", -1) <= MAX_DELAY
        ):
            raise ValueError("Invalid recorded action")
    return d


def history(folder):
    rows = []
    for p in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:50]:
        try:
            d = load(folder, p.stem)
            rows.append(
                {
                    "id": d["id"],
                    "app": d["app"],
                    "steps": len(d["steps"]),
                    "candidates": d["candidates"],
                }
            )
        except (OSError, ValueError, KeyError):
            pass
    return rows
