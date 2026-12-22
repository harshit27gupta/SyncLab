"""Independently verify one synthetic note created in unmodified Grocy KMP."""

import argparse
import datetime
import json
import threading
import time
import uuid

from grocy_calibrate import api
from grocy_ui import ROOT, adb, check_device, label, nodes, screenshot, tap, text

KEY = (ROOT / "local-test-key").read_text().strip()
REPORT = ROOT / "independent-results"
PATH = "/api/objects/shopping_list"


def oracle(note):
    data = api(18776, KEY, "GET", PATH)
    rows = [
        {"id": r["id"], "list_id": r["shopping_list_id"], "amount": r["amount"]}
        for r in data
        if r.get("note") == note
    ]
    return {"count": len(rows), "rows": rows}


def trace():
    return json.loads((ROOT / "grocy-live-trace.json").read_text())


def arm(fault, runid):
    tmp = ROOT / "arm.tmp"
    tmp.write_text(
        json.dumps(
            {"id": runid, "method": "POST" if fault else None, "path": PATH, "occurrence": 1}
        )
    )
    tmp.replace(ROOT / "arm.json")


def labels():
    return [label(n) for n in nodes() if label(n)]


def save_run(mode, note):
    check_device()
    assert oracle(note)["count"] == 0
    runid = uuid.uuid4().hex
    # Home/start screen is verified before entering add form.
    assert "Add item" in labels()
    start_seq = trace()["events"][-1]["seq"]
    tap("Add item")
    adb("shell", "input", "keyevent", "KEYCODE_BACK")
    time.sleep(0.3)
    tap("Note")
    text(note)
    adb("shell", "input", "keyevent", "KEYCODE_BACK")
    time.sleep(0.3)
    assert note in labels()
    screenshot(REPORT / f"{note}-input.png")
    arm(mode == "fault", runid)
    t0 = time.monotonic()
    stop = threading.Event()
    samples = []

    def poll():
        last = None
        while not stop.is_set():
            try:
                v = oracle(note)
                if v != last:
                    samples.append({"elapsed_ms": round((time.monotonic() - t0) * 1000), **v})
                    last = v
            except Exception as e:
                samples.append(
                    {"elapsed_ms": round((time.monotonic() - t0) * 1000), "error": type(e).__name__}
                )
                break
            stop.wait(0.18)

    w = threading.Thread(target=poll, daemon=True)
    w.start()
    try:
        tap("Save")
        time.sleep(2)
        current = oracle(note)
        # Capture exact UI after the one save; no separate user add action.
        ui = labels()
        screenshot(REPORT / f"{note}-after.png")
        if mode == "fault" and current["count"] < 2:
            # An explicit navigation to the shopping list is a normal refresh,
            # not a second add. Capture whether the repository replays pending.
            if "Shopping list" in ui:
                tap("Shopping list")
                time.sleep(3)
                ui = labels()
                screenshot(REPORT / f"{note}-refresh.png")
        final = oracle(note)
    finally:
        stop.set()
        w.join(timeout=2)
    captured = trace()
    events = [
        e
        for e in captured["events"]
        if e["seq"] > start_seq and e["method"] == "POST" and e["path"] == PATH
    ]
    report = {
        "note": note,
        "mode": mode,
        "time": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "source": "upstream Grocy Android UI save",
        "before": {"count": 0, "rows": []},
        "observations": samples,
        "after": final,
        "fault_fired": any(e["action"] == "withheld_2xx" for e in events),
        "post_events": events,
        "ui_labels": ui,
        "arm_id": runid,
    }
    report["verdict"] = (
        "duplicate"
        if mode == "fault" and report["fault_fired"] and final["count"] > 1 and len(events) >= 2
        else "pass"
        if mode == "baseline"
        and final["count"] == 1
        and not report["fault_fired"]
        and len(events) == 1
        else "inconclusive"
    )
    (REPORT / f"{note}.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != "ui_labels"}, indent=2), flush=True)
    # Restore Home if normal navigation entered shopping list.
    if "Add item" not in labels():
        adb("shell", "input", "keyevent", "KEYCODE_BACK")
        time.sleep(0.5)
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["baseline", "fault"])
    p.add_argument("note")
    a = p.parse_args()
    save_run(a.mode, a.note)
