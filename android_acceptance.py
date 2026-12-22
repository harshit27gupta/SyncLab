#!/usr/bin/env python3
"""Android gate: run on an emulator you own. No production traffic."""

import argparse
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET

from network_acceptance import (
    Events,
    Fault,
    backend_handler,
    http_request,
    init_db,
    now,
    proxy_handler,
    server,
)

APP = "com.synclab.freshcart"
ROOT = pathlib.Path(__file__).resolve().parent
PORT = 8765


def command(args, timeout=120, require=True):
    proc = subprocess.run(
        args, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout
    )
    if require and proc.returncode:
        raise RuntimeError(f"Command failed: {args}\n{proc.stdout}")
    return proc


def adb(serial, *args, **kwargs):
    return command(["adb", "-s", serial, *args], **kwargs)


def require_tools(serial, paths, driver):
    for name in ("adb", "maestro") if driver == "maestro" else ("adb",):
        if shutil.which(name) is None:
            raise RuntimeError(f"{name} not installed")
    if not serial.startswith("emulator-"):
        raise RuntimeError(
            "Use a dedicated, locally controlled Android emulator, not a physical device."
        )
    if adb(serial, "get-state").stdout.strip() != "device":
        raise RuntimeError("Emulator is not ready")
    if "SyncLab_Test_API30" not in adb(serial, "emu", "avd", "name").stdout.splitlines():
        raise RuntimeError("Refusing to run on an AVD other than SyncLab_Test_API30.")
    if adb(serial, "shell", "getprop", "sys.boot_completed").stdout.strip() != "1":
        raise RuntimeError("Wait for Android boot")
    for p in paths:
        if not p.is_file():
            raise RuntimeError(f"APK not found: {p}")


def client_events(logs, run_id):
    result = []
    for line in logs.splitlines():
        try:
            e = json.loads(line.strip())
        except (ValueError, TypeError):
            continue
        if isinstance(e, dict) and e.get("run_id") == run_id and "kind" in e:
            result.append(e)
    return result


def verdict(
    proxy_events, app_events, orders, intent, fault_enabled, fault_fired, ui_ok, expected=1
):
    proxy_requests = [e for e in proxy_events if e["kind"] == "request"]
    app_requests = [e for e in app_events if e["kind"] == "attempt"]
    errors = [e for e in app_events if e["kind"] == "transport_error"]
    received = [e for e in app_events if e["kind"] == "response_received"]
    attributed = bool(app_requests) and [e["key"] for e in proxy_requests] == [
        e["key"] for e in app_requests
    ]
    if fault_enabled:
        fault_proven = (
            fault_fired
            and len(errors) == 1
            and errors[0]["number"] == 1
            and len(received) == 1
            and received[0]["number"] == 2
            and len(app_requests) == 2
        )
    else:
        fault_proven = (
            not fault_fired
            and not errors
            and len(received) == 1
            and received[0]["number"] == 1
            and len(app_requests) == 1
        )
    acknowledged = bool(received) and 200 <= int(received[-1]["detail"]) < 300
    valid_orders = orders is not None and all(o["purchase_intent"] == intent for o in orders)
    if not (valid_orders and attributed and fault_proven and acknowledged and ui_ok):
        status = "INCONCLUSIVE"
    else:
        status = "PASSED" if len(orders) == expected else "FAILED"
    return dict(
        status=status,
        observed=len(orders) if orders is not None else None,
        attempts=len(app_requests),
        proxy_attempts=len(proxy_requests),
        retry_attributed=attributed,
        fault_proven=fault_proven,
        client_acknowledged=acknowledged,
        ui_confirmed=ui_ok,
    )


def adb_find_text(serial, text, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        dump = adb(
            serial,
            "shell",
            "uiautomator",
            "dump",
            "/sdcard/synclab-ui.xml",
            timeout=15,
            require=False,
        )
        if dump.returncode:
            time.sleep(0.3)
            continue
        raw = adb(
            serial, "shell", "cat", "/sdcard/synclab-ui.xml", timeout=10, require=False
        ).stdout
        try:
            tree = ET.fromstring(raw)
        except ET.ParseError:
            time.sleep(0.3)
            continue
        for node in tree.iter("node"):
            if node.get("package") == APP and text.casefold() in (
                node.get("text", "").casefold(),
                node.get("content-desc", "").casefold(),
            ):
                coords = [int(x) for x in re.findall(r"\d+", node.get("bounds", ""))]
                if len(coords) == 4:
                    return (int((coords[0] + coords[2]) / 2), int((coords[1] + coords[3]) / 2))
        time.sleep(0.3)
    return None


def checkout_with_adb(serial):
    hit = adb_find_text(serial, "Place order", 20)
    if hit is None:
        return False, "ADB UI: Place order control not visible."
    adb(serial, "shell", "input", "tap", str(hit[0]), str(hit[1]))
    ok = adb_find_text(serial, "Order confirmed", 25) is not None
    return ok, "ADB UI: tapped actual Place order; " + (
        "Order confirmed visible." if ok else "Order confirmed not visible."
    )


def run_case(
    serial,
    name,
    backend,
    build,
    fault_enabled,
    fault_path="/orders",
    inspect=True,
    dedup=True,
    driver="adb",
):
    started = now()
    e = Events()
    fault = Fault(fault_enabled, fault_path)
    run_id = str(uuid.uuid4())
    reset_status, _ = http_request(backend, "POST", "/test/reset", {})
    if reset_status != 200:
        raise RuntimeError("Backend reset failed")
    e.log("runner", "reset_acknowledged", status=reset_status)
    if inspect:
        code, data = http_request(backend, "GET", "/test/orders")
        if code != 200 or json.loads(data)["orders"]:
            raise RuntimeError("Could not establish an empty backend")
        e.log("backend_check", "initial_order_count", observed=0)
    # Clear only our synthetic app on the dedicated emulator.
    if "Success" not in adb(serial, "shell", "pm", "clear", APP).stdout:
        raise RuntimeError("Synthetic app clear failed")
    ui_output = ""
    ui_ok = False
    with server(proxy_handler(backend, fault, e), port=PORT):
        adb(
            serial,
            "shell",
            "am",
            "start",
            "-W",
            "-n",
            APP + "/.MainActivity",
            "--es",
            "run_id",
            run_id,
        )
        try:
            if driver == "maestro":
                proc = command(
                    ["maestro", "--device", serial, "test", str(ROOT / "checkout.yaml")],
                    timeout=90,
                    require=False,
                )
                ui_ok = proc.returncode == 0
                ui_output = proc.stdout
            else:
                ui_ok, ui_output = checkout_with_adb(serial)
        except subprocess.TimeoutExpired as err:
            ui_output = f"Maestro timed out: {err}"
        # Preserve the app's own clock and event order; never pretend the host and device clocks match.
        logs = adb(serial, "logcat", "-d", "-v", "raw", "-s", "SyncLabCheckout:I", "*:S").stdout
        events = client_events(logs, run_id)
    orders = None
    if inspect:
        try:
            code, data = http_request(backend, "GET", "/test/orders")
            if code == 200:
                orders = json.loads(data)["orders"]
                e.log("backend_check", "order_count", observed=len(orders))
        except (OSError, ValueError):
            orders = None
    v = verdict(e.events, events, orders, run_id, fault_enabled, fault.fired, ui_ok)
    return {
        "schema_version": "0.1",
        "kind": "android_debug_acceptance",
        "case": name,
        "started_at": started,
        "run_id": run_id,
        "config": {
            "build": build,
            "fault": {
                "match": {"method": "POST", "path": fault_path},
                "phase": "after_2xx",
                "action": "withhold_response" if fault_enabled else "none",
                "count": 1 if fault_enabled else 0,
            },
            "assertion": {"source": "backend", "metric": "orders", "operator": "eq", "expected": 1},
            "backend_inspection": inspect,
            "server_deduplication": dedup,
        },
        **v,
        "fault_fired": fault.fired,
        "orders": orders,
        "host_events": e.events,
        "device_events": events,
        "ui_driver": driver,
        "ui_log": ui_output[-8000:],
        "timebase_note": "Host monotonic clock and device monotonic clock are separate; correlate by idempotency key and attempt number.",
    }


def expected_check(c, expected_status, expected_count, expected_attempts, same_key=None):
    if (c["status"], c["observed"], c["attempts"]) != (
        expected_status,
        expected_count,
        expected_attempts,
    ):
        return False
    if not c["retry_attributed"]:
        return False
    if c["case"].startswith("A4") and c["fault_fired"]:
        return False
    if c["case"].startswith("A5") and (
        c["orders"] is not None
        or not c["fault_proven"]
        or any(e["source"] == "backend_check" for e in c["host_events"])
    ):
        return False
    if expected_status != "INCONCLUSIVE" and not c["fault_proven"]:
        return False
    if same_key is not None:
        keys = [e["key"] for e in c["device_events"] if e["kind"] == "attempt"]
        if (len(set(keys)) == 1) != same_key:
            return False
    return True


def run(args):
    apks = {"buggy": args.buggy_apk.resolve(), "fixed": args.fixed_apk.resolve()}
    require_tools(args.serial, apks.values(), args.driver)
    cases = []

    def execute(
        backend,
        build,
        name,
        count,
        expected_status,
        expected_count,
        expected_attempts,
        same_key=None,
        **kw,
    ):
        adb(args.serial, "install", "-r", str(apks[build]), timeout=120)
        for i in range(count):
            row = run_case(
                args.serial, f"{name} #{i + 1}", backend, build, driver=args.driver, **kw
            )
            row["acceptance_met"] = expected_check(
                row, expected_status, expected_count, expected_attempts, same_key
            )
            cases.append(row)
            print(
                f"{row['case']}: {row['status']}; stored={row['observed']} attempts={row['attempts']}; {'expected' if row['acceptance_met'] else 'UNEXPECTED'}",
                flush=True,
            )
            # Checkpoint evidence even if later runs fail.
            args.out.write_text(
                json.dumps(
                    {
                        "schema_version": "0.1",
                        "kind": "android_debug_acceptance",
                        "partial": True,
                        "test_cases": cases,
                    },
                    indent=2,
                )
            )

    n1, n2 = (1, 1) if args.quick else (10, 20)
    with tempfile.TemporaryDirectory(prefix="synclab-android-") as folder:
        db = pathlib.Path(folder) / "orders.sqlite"
        init_db(db)
        with server(backend_handler(db, True)) as backend:
            execute(backend, "buggy", "A1 baseline", n1, "PASSED", 1, 1, fault_enabled=False)
            execute(
                backend, "buggy", "A2 regression", n2, "FAILED", 2, 2, False, fault_enabled=True
            )
            execute(backend, "fixed", "A3 fixed", n2, "PASSED", 1, 2, True, fault_enabled=True)
            execute(
                backend,
                "buggy",
                "A4 unmatched fault",
                1,
                "INCONCLUSIVE",
                1,
                1,
                fault_enabled=True,
                fault_path="/typo",
            )
            execute(
                backend,
                "buggy",
                "A5 no backend evidence",
                1,
                "INCONCLUSIVE",
                None,
                2,
                False,
                fault_enabled=True,
                inspect=False,
            )
            execute(
                backend, "buggy", "A8 before reset", 1, "FAILED", 2, 2, False, fault_enabled=True
            )
            execute(backend, "fixed", "A8 after reset", 1, "PASSED", 1, 2, True, fault_enabled=True)
        with server(backend_handler(db, False)) as backend:
            execute(
                backend,
                "fixed",
                "A7 no dedup",
                1,
                "FAILED",
                2,
                2,
                True,
                fault_enabled=True,
                dedup=False,
            )
    success = all(c["acceptance_met"] for c in cases)
    args.out.write_text(
        json.dumps(
            {
                "schema_version": "0.1",
                "kind": "android_debug_acceptance",
                "partial": False,
                "all_acceptance_checks_passed": success,
                "test_cases": cases,
            },
            indent=2,
        )
    )
    return 0 if success else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--serial", required=True)
    p.add_argument("--buggy-apk", type=pathlib.Path, required=True)
    p.add_argument("--fixed-apk", type=pathlib.Path, required=True)
    p.add_argument("--out", type=pathlib.Path, default=pathlib.Path("android-result.json"))
    p.add_argument("--driver", choices=("adb", "maestro"), default="adb")
    p.add_argument("--quick", action="store_true", help="one each of A1-A3 before full trials")
    args = p.parse_args()
    try:
        raise SystemExit(run(args))
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as e:
        print(f"INCONCLUSIVE: {e}")
        raise SystemExit(2)
