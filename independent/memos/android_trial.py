"""Exercise the released Moe Memos app on SyncLab's own KVM emulator.

Server calibration is separate: this adapter performs one UI Post action per
trial and polls independent server state. No scripted create/retry requests.
"""

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studio"))
from apk_upload import store_upload  # noqa: E402
from calibrate import matching, request  # noqa: E402
from repeats import persist_trial, schedule, summarize  # noqa: E402
from server import SDK, UPLOADS, Studio  # noqa: E402

APK_SHA256 = "4e260f299c791548256b3ad9cc6631d9c7dea6c0b6b6ad388e6bb16f27d8ac24"


class UI:
    def __init__(self, studio):
        self.studio = studio
        self.actions = []
        self.action_start = time.monotonic_ns()

    def begin_trial(self, clock_start=None):
        self.actions.clear()
        self.action_start = clock_start if clock_start is not None else time.monotonic_ns()

    def record_action(self, action, label=None):
        event = {
            "action": action,
            "elapsed_ms": round((time.monotonic_ns() - self.action_start) / 1e6, 3),
        }
        if label is not None:
            event["label"] = label
        self.actions.append(event)

    @property
    def post_taps(self):
        return sum(e["action"] == "tap" and e.get("label") == "Post" for e in self.actions)

    def hierarchy(self):
        self.studio.check()
        if not self.studio.owns():
            raise RuntimeError("Refusing to use any other Android device")
        dumped = self.studio.adb(
            "shell", "uiautomator", "dump", "/sdcard/synclab-ui.xml", timeout=20
        )
        if dumped.returncode:
            raise RuntimeError("UIAutomator dump failed")
        xml = self.studio.adb("shell", "cat", "/sdcard/synclab-ui.xml")
        return list(ET.fromstring(xml.stdout).iter("node"))

    def wait(self, selector, timeout=35):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                found = [node for node in self.hierarchy() if selector(node.attrib)]
                if found:
                    return found
            except ET.ParseError:
                pass
            time.sleep(1)
        raise RuntimeError("Expected UI control not found")

    def tap(self, node, label=None):
        coords = [int(value) for value in re.findall(r"\d+", node.attrib["bounds"])]
        if len(coords) != 4:
            raise ValueError("Invalid UI bounds")
        x1, y1, x2, y2 = coords
        self.studio.input_action("tap", {"x": (x1 + x2) // 2, "y": (y1 + y2) // 2})
        self.record_action("tap", label)

    def click(self, *labels):
        nodes = self.wait(
            lambda a: (
                a.get("enabled") == "true"
                and (a.get("text") in labels or a.get("content-desc") in labels)
            )
        )
        # Prefer a clickable accessibility node when available.
        node = next((node for node in nodes if node.attrib.get("clickable") == "true"), nodes[0])
        label = next(
            label
            for label in labels
            if label in (node.attrib.get("text"), node.attrib.get("content-desc"))
        )
        self.tap(node, label)

    def edits(self, expected):
        nodes = self.wait(lambda a: a.get("class") == "android.widget.EditText")
        if len(nodes) != expected:
            raise RuntimeError(f"Expected {expected} editable fields; found {len(nodes)}")
        return nodes

    def type_at(self, field, value):
        self.tap(field, "editable field")
        if not re.fullmatch(r"[a-zA-Z0-9:/._-]+", value):
            raise ValueError("Only synthetic safe text accepted")
        result = self.studio.adb("shell", "input", "text", value)
        if result.returncode:
            raise RuntimeError("Android input failed")
        self.record_action("type_text")  # Never log the value; login also uses this helper.

    def hide_keyboard(self):
        state = self.studio.adb("shell", "dumpsys", "input_method").stdout
        if "mInputShown=true" in state or "mIsInputViewShown=true" in state:
            self.studio.input_action("back", {})
            self.record_action("back", "dismiss keyboard")


def create_pat(port, access):
    response = request(
        port,
        "POST",
        "/api/users/synclab/personalAccessTokens",
        {"personalAccessToken": {"description": "Disposable SyncLab Android trial"}},
        access,
    )
    token = response.get("token")
    if not token or not token.startswith("memos_pat_"):
        raise RuntimeError("Personal access token setup failed")
    return token


def login(ui, token):
    # Release 2.2.0's published source defines Add Memos Account, Host and Access Token.
    options = ui.wait(
        lambda a: (
            a.get("text") in ("Add Memos Account", "Host") or a.get("content-desc") == "Address"
        )
    )
    if any(node.attrib.get("text") == "Add Memos Account" for node in options):
        ui.click("Add Memos Account")
    fields = ui.edits(3)
    ui.type_at(fields[1], "http://10.0.2.2:18777")
    ui.hide_keyboard()
    ui.type_at(ui.edits(3)[2], token)
    ui.hide_keyboard()
    ui.click("Add Account")
    ui.wait(lambda a: a.get("text") == "New Memo" or a.get("content-desc") == "Compose", 60)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def evaluate_trial(mode, fault_fired, events, persisted, note_visible, app_foreground=True):
    """Evaluate only observed evidence; missing fault/UI coverage is inconclusive."""
    mutations = [
        event
        for event in events
        if event["method"] == "POST"
        and event["path"] == "/api/memos"
        and 200 <= event["upstream_status"] < 300
    ]
    if mode == "fault" and not fault_fired:
        return "INCONCLUSIVE", "The requested lost-response fault did not fire."
    if not mutations:
        return "INCONCLUSIVE", "No successful note-creation mutation was observed."
    if persisted is None:
        return "INCONCLUSIVE", "No independent final server state was collected."
    if persisted != 1:
        return "ASSERTION_FAILED", "The independent backend count differs from one note."
    if not app_foreground or not note_visible:
        return (
            "INCONCLUSIVE",
            "Backend count is correct, but the note was not visible in sampled UI.",
        )
    return "PASS", "One note visible on Android and exactly one persisted note at observation end."


def trial(studio, ui, port, access, mode, output, observe_seconds=60, keep_alive=False):
    ui.begin_trial()
    note = f"SyncLab-{mode}-{secrets.token_hex(8)}"
    before = None
    timeline = []
    events = []
    fired = False
    proxy_started = False
    errors = []
    note_visible = sync_warning_visible = None
    app_foreground = False
    screenshot = None
    observation_complete = False
    proxy_drained = False
    unresolved_requests = 0
    started = None
    clock_start = None

    def record_error(stage, exc):
        # Never store exception text or raw XML; they may contain test credentials.
        errors.append({"stage": stage, "error": type(exc).__name__})

    try:
        before = matching(port, access, note)
        if before:
            raise RuntimeError("Synthetic note already existed")
        studio.foreground()
        studio.manual(
            {
                "upstream": port,
                "method": "POST" if mode == "fault" else "",
                "path": "/api/memos",
                "occurrence": 1,
                "keep_alive": keep_alive,
            }
        )
        proxy_started = True
        clock_start = studio.trace.start
        ui.begin_trial(clock_start)
        ui.click("New Memo", "Compose")
        editor = ui.edits(1)[0]
        ui.type_at(editor, note)
        ui.hide_keyboard()
        ui.click("Post")
        started = time.monotonic_ns()
        for _ in range((observe_seconds + 1) // 2):
            time.sleep(2)
            ids = matching(port, access, note)
            timeline.append(
                {
                    "elapsed_seconds": round((time.monotonic_ns() - started) / 1e9, 3),
                    "elapsed_ms": round((time.monotonic_ns() - clock_start) / 1e6, 3),
                    "sample_kind": "interval",
                    "persisted": len(ids),
                    "distinct_record_ids": ids,
                }
            )
        observation_complete = True
    except Exception as exc:
        record_error("trial_execution", exc)
    # Foreground loss is an observation, not an exception that erases earlier data.
    try:
        app_foreground = studio.foreground() is True
        if app_foreground:
            nodes = ui.hierarchy()
            note_visible = any(note in (node.attrib.get("text") or "") for node in nodes)
            sync_warning_visible = any(
                node.attrib.get("text") in ("Memo not synced", "Sync Failed", "Unsynced changes")
                or node.attrib.get("content-desc")
                in ("Memo not synced", "Sync Failed", "Unsynced changes")
                for node in nodes
            )
    except Exception as exc:
        record_error("foreground_or_hierarchy", exc)
    try:
        app_foreground = studio.foreground() is True
    except Exception as exc:
        app_foreground = False
        note_visible = sync_warning_visible = None
        record_error("foreground_before_screenshot", exc)
    if not app_foreground:
        note_visible = sync_warning_visible = None
    try:
        # screen() independently insists on the owned emulator. Diagnostic screenshots
        # outside the app stay in the run artifact; the public evidence gate rejects them.
        candidate = output / f"{mode}-after.png"
        candidate.write_bytes(studio.screen())
        screenshot = candidate
    except Exception as exc:
        record_error("screenshot", exc)
    # No more client mutations may start once drain begins. Wait for all
    # admitted requests to finish before reading the final independent state.
    try:
        studio.stop_proxy(drain=True)
        proxy_drained = proxy_started
    except Exception as exc:
        record_error("stop_proxy", exc)
    if proxy_started and studio.trace is not None:
        with studio.trace.lock:
            events = list(studio.trace.events)
            fired = studio.trace.fired
            unresolved_requests = studio.trace.unresolved_requests
    if unresolved_requests:
        errors.append({"stage": "proxy_drain", "error": "UnresolvedUpstreamResponse"})
    final_sample_collected = False
    if proxy_drained and started is not None:
        try:
            ids = matching(port, access, note)
            sampled_ns = time.monotonic_ns()
            timeline.append(
                {
                    "elapsed_seconds": round((sampled_ns - started) / 1e9, 3),
                    "elapsed_ms": round((sampled_ns - clock_start) / 1e6, 3),
                    "sample_kind": "final_after_drain",
                    "persisted": len(ids),
                    "distinct_record_ids": ids,
                }
            )
            final_sample_collected = True
        except Exception as exc:
            record_error("final_server_sample", exc)
    observation_complete = (
        observation_complete
        and proxy_drained
        and final_sample_collected
        and not unresolved_requests
    )
    final = timeline[-1]["persisted"] if final_sample_collected else None
    verdict, reason = evaluate_trial(mode, fired, events, final, note_visible, app_foreground)
    actions = list(ui.actions)
    post_taps = ui.post_taps
    if post_taps != 1 or before != []:
        verdict, reason = (
            "INCONCLUSIVE",
            "Exactly one Post and a zero-record baseline were not verified.",
        )
    elif not observation_complete and not (
        verdict == "ASSERTION_FAILED" and final is not None and final > 1
    ):
        verdict, reason = "INCONCLUSIVE", "The requested observation window did not complete."
    elif verdict == "PASS" and (screenshot is None or errors):
        verdict, reason = "INCONCLUSIVE", "Required UI or capture evidence was not collected."
    return {
        "mode": mode,
        "single_ui_post": post_taps == 1,
        "ui_post_taps": post_taps,
        "connection_policy": "keep_alive" if keep_alive else "close",
        "connection_observations": {
            "downstream_reused_requests": sum(
                e.get("downstream_request_index", 0) > 1 for e in events
            ),
            "upstream_reused_requests": sum(
                e.get("upstream_connection_reused") is True for e in events
            ),
            "fault_on_reused_downstream": any(
                e.get("action") == "withheld_2xx" and e.get("downstream_request_index", 0) > 1
                for e in events
            ),
        }
        if keep_alive
        else None,
        "before_persisted": len(before) if before is not None else None,
        "expected_persisted": 1,
        "actual_persisted": final,
        "fault_fired": fired,
        "fault_spec": {"method": "POST", "path": "/api/memos", "occurrence": 1}
        if mode == "fault"
        else None,
        "observation_seconds": timeline[-1]["elapsed_seconds"] if timeline else None,
        "observation_complete": observation_complete,
        "proxy_drained": proxy_drained,
        "unresolved_requests": unresolved_requests,
        "clock_origin": "proxy_trace_monotonic",
        "errors": errors,
        "ui_actions": actions,
        "verdict": verdict,
        "reason": reason,
        "ui_observations": {
            "app_foreground": app_foreground,
            "note_text_visible": note_visible,
            "sync_warning_visible": sync_warning_visible,
        },
        "verdict_scope": "One observed note creation and backend consistency over the sampled window.",
        "timeline": timeline,
        "events": events,
        "evidence": screenshot.name if screenshot is not None else None,
        "evidence_sha256": hashlib.sha256(screenshot.read_bytes()).hexdigest()
        if screenshot is not None
        else None,
        "note": note,
    }


def source_commit():
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise RuntimeError("Cannot identify tested source commit")
    if os.environ.get("GITHUB_SHA") and os.environ["GITHUB_SHA"] != commit:
        raise RuntimeError("Checked-out source differs from GITHUB_SHA")
    dirty = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, text=True
    )
    if dirty.strip():
        raise RuntimeError("Commit tracked source changes before running evidence tests")
    return commit


def run(
    binary,
    apk,
    output,
    port,
    repeats=1,
    observe_seconds=60,
    modes=("clean", "fault"),
    keep_alive=False,
):
    planned = schedule(repeats, modes)
    commit = source_commit()
    if not 10 <= observe_seconds <= 120:
        raise ValueError("Observation window must be 10–120 seconds")
    if hashlib.sha256(apk.read_bytes()).hexdigest() != APK_SHA256:
        raise ValueError("APK digest differs from official pinned release")
    output.mkdir(parents=True, exist_ok=True)
    report = {
        "schema_version": "1.5",
        "started_at": utc_now(),
        "runner": {
            "github_run_id": os.environ.get("GITHUB_RUN_ID"),
            "commit": commit,
            "emulator_managed_by_synclab": True,
        },
        "kind": "independent Android application test",
        "app": "Moe Memos 2.2.0",
        "server": "Memos 26.11.3",
        "apk_sha256": APK_SHA256,
        "trials": [],
        "coverage": {"planned": len(planned), "completed": [], "ui_trials": 0},
        "repeat_count_per_mode": repeats,
        "connection_policy": "keep_alive" if keep_alive else "close",
        "modes": list(modes),
        "observation_seconds_requested": observe_seconds,
        "isolation": "Fresh disposable server for the suite; unique synthetic marker and zero matching records before each trial.",
        "status": "INCONCLUSIVE",
    }
    studio = Studio()
    stage = "server_boot"
    with tempfile.TemporaryDirectory(prefix="synclab-memos-android-") as folder:
        path = Path(folder)
        config, data = path / "config", path / "data"
        config.mkdir()
        data.mkdir()
        password = secrets.token_urlsafe(24)
        (config / "bootstrap.json").write_text(
            json.dumps(
                {
                    "users": [
                        {
                            "name": "users/synclab",
                            "username": "synclab",
                            "role": "ADMIN",
                            "password": password,
                        }
                    ]
                }
            )
        )
        with (path / "server.log").open("w") as log:
            server = subprocess.Popen(
                [
                    str(binary),
                    "--addr",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--data",
                    str(data),
                    "--config-dir",
                    str(config),
                ],
                stdout=log,
                stderr=log,
            )
            try:
                for _ in range(60):
                    if server.poll() is not None:
                        raise RuntimeError("Memos server exited")
                    try:
                        access = request(
                            port,
                            "POST",
                            "/api/auth/signin",
                            {"passwordCredentials": {"username": "synclab", "password": password}},
                        )["accessToken"]
                        break
                    except OSError:
                        time.sleep(0.5)
                else:
                    raise RuntimeError("Memos server boot timeout")
                stage = "create_synthetic_token"
                pat = create_pat(port, access)
                stage = "apk_inspect"
                with apk.open("rb") as stream:
                    meta = store_upload(stream, apk.stat().st_size, apk.name, UPLOADS, SDK)
                if meta["package"] != "me.mudkip.moememos" or meta["version"] != "2.2.0":
                    raise RuntimeError("Unexpected APK package or version")
                stage = "emulator_boot"
                studio.start_device()
                stage = "apk_install"
                studio.install(meta["id"])
                studio.manual(
                    {"upstream": port, "method": "", "path": "", "keep_alive": keep_alive}
                )
                ui = UI(studio)
                stage = "app_login"
                login(ui, pat)
                studio.stop_proxy()
                for index, mode in planned:
                    stage = f"{index:02d}-{mode}_trial"
                    folder = output / f"{index:02d}-{mode}"
                    folder.mkdir(exist_ok=True)
                    try:
                        result = trial(
                            studio, ui, port, access, mode, folder, observe_seconds, keep_alive
                        )
                    except Exception as exc:
                        result = {
                            "verdict": "INCONCLUSIVE",
                            "error": type(exc).__name__,
                            "reason": "Trial did not complete; further trials stopped",
                            "ui_actions": list(ui.actions),
                            "ui_post_taps": ui.post_taps,
                            "single_ui_post": ui.post_taps == 1,
                        }
                        report["trials"].append(
                            persist_trial(output, index, mode, {**result, "source_commit": commit})
                        )
                        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
                        raise
                    report["trials"].append(
                        persist_trial(output, index, mode, {**result, "source_commit": commit})
                    )
                    report["coverage"]["completed"].append(f"{index:02d}-{mode}")
                    report["coverage"]["ui_trials"] += 1
                    report["summary"] = summarize(report["trials"], repeats, modes)
                    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
                    print(
                        f"{index:02d} {mode}: {result['verdict']} ({result['actual_persisted']} persisted)",
                        flush=True,
                    )
                    if (
                        not result.get("ui_observations", {}).get("app_foreground")
                        or result["verdict"] == "INCONCLUSIVE"
                    ):
                        break
                report["status"] = (
                    "COMPLETE"
                    if len(report["trials"]) == len(planned)
                    and all(t["verdict"] in ("PASS", "ASSERTION_FAILED") for t in report["trials"])
                    else "INCONCLUSIVE"
                )
            except Exception as exc:
                # Never capture the login screen or raw XML; it may contain a test token.
                report["error"] = type(exc).__name__
                report["failed_stage"] = stage
                if stage == "emulator_boot":
                    # Only a pre-login emulator boot log can be included safely.
                    report["diagnostic"] = str(exc)[:500]
                    boot_log = ROOT / "studio" / "emulator.log"
                    if boot_log.exists():
                        tail = boot_log.read_text(errors="replace").splitlines()[-100:]
                        report["emulator_boot_log_tail"] = "\n".join(tail)[-16000:]
                report["status"] = "INCONCLUSIVE"
            finally:
                report["finished_at"] = utc_now()
                report["summary"] = summarize(report["trials"], repeats, modes)
                # Write the report even if an accessibility selector or boot fails.
                (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
                try:
                    if (
                        studio.owns()
                        and studio.active_app
                        and studio.active_app["package"] == "me.mudkip.moememos"
                    ):
                        studio.adb("shell", "pm", "clear", "me.mudkip.moememos", timeout=20)
                    studio.stop()
                finally:
                    server.terminate()
                    server.wait(timeout=10)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=1, help="Number of clean/fault pairs, 1–20")
    parser.add_argument(
        "--observe-seconds",
        type=int,
        default=60,
        help="Bounded observation per trial, 10–120 seconds",
    )
    parser.add_argument("--fault-only", action="store_true", help="Run only fault repetitions")
    parser.add_argument(
        "--keep-alive",
        action="store_true",
        help="Permit persistent HTTP/1.1 connections and record actual reuse",
    )
    args = parser.parse_args()
    result = run(
        args.binary.resolve(),
        args.apk.resolve(),
        args.output,
        5230,
        args.repeat,
        args.observe_seconds,
        ("fault",) if args.fault_only else ("clean", "fault"),
        args.keep_alive,
    )
    print(json.dumps({"status": result["status"], "trials": len(result["trials"])}))
    if result["status"] != "COMPLETE":
        sys.exit(1)
