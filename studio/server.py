"""Local SyncLab Studio. No cloud service, credentials or shared devices."""

import http.client
import http.server
import json
import os
import pathlib
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import uuid
from urllib.parse import urlsplit

from frontend_assets import get_frontend_asset
from session_queue import SessionQueue, SessionWorker

ROOT = pathlib.Path(__file__).resolve().parents[1]
LAB = ROOT / "independent"
sys.path.insert(0, str(LAB))
import showcase
from apk_upload import delete_upload, get_upload, list_uploads, store_upload
from journey import Recorder
from journey import history as journey_history
from journey import load as load_journey
from loopback_proxy import MUTATIONS, Trace, make_proxy

SDK = pathlib.Path(os.environ.get("ANDROID_HOME", str(pathlib.Path.home() / "Library/Android/sdk")))
ADB = SDK / "platform-tools/adb"
SERIAL = "emulator-5590"
AVD = "SyncLab_Test_API30"
PORT = 18778
PROXY = 18777
OUTPUT = ROOT / "studio" / "runs"
UPLOADS = ROOT / "studio" / "uploads"
JOURNEYS = ROOT / "studio" / "journeys"
HOSTED = os.environ.get("SYNCLAB_HOSTED") == "1"
QUEUE = None
WORKER = None
PREVIEW = None


class Studio:
    def __init__(self):
        self.lock = threading.RLock()
        self.device = None
        self.lab = None
        self.proxy = None
        self.trace = None
        self.busy = False
        self.message = "Ready. Start a dedicated Android emulator."
        self.mode = None
        self.report = None
        self.job = None
        self.oracle = None
        self.active_app = None
        self.recorder = None
        self.showcase_summary = None
        try:
            self.showcase_summary = json.loads(
                (OUTPUT.parent / "showcase-summary.json").read_text()
            )
        except (OSError, ValueError):
            pass
        saved = sorted(OUTPUT.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if saved:
            try:
                self.report = json.loads(saved[0].read_text())
            except (OSError, ValueError):
                pass

    def adb(self, *args, timeout=30):
        return subprocess.run(
            [str(ADB), "-s", SERIAL, *args], capture_output=True, text=True, timeout=timeout
        )

    def dedicated(self):
        p = self.adb("emu", "avd", "name", timeout=5)
        return p.returncode == 0 and p.stdout.splitlines()[:1] == [AVD]

    def check(self):
        if (
            not self.dedicated()
            or self.adb("shell", "getprop", "sys.boot_completed").stdout.strip() != "1"
        ):
            raise RuntimeError("Dedicated emulator not ready")

    def owns(self):
        return self.device is not None and self.device.poll() is None and self.dedicated()

    def start_device(self):
        if self.device and self.device.poll() is None:
            self.check()
            return
        if any(
            line.split()[:1] == [SERIAL]
            for line in subprocess.run(
                [str(ADB), "devices"], capture_output=True, text=True, timeout=10
            ).stdout.splitlines()
        ):
            raise RuntimeError("Port 5590 already occupied; refusing to reuse any existing device")
        if HOSTED:
            if not pathlib.Path("/dev/kvm").is_char_device() or not os.access(
                "/dev/kvm", os.R_OK | os.W_OK
            ):
                raise RuntimeError("Hosted worker requires accessible Linux /dev/kvm")
            subprocess.run([str(SDK / "emulator/emulator"), "-accel-check"], check=True, timeout=10)
        # Virtualize CPU with KVM, but do not depend on a physical host GPU.
        flags = (
            [
                "-accel",
                "on",
                "-wipe-data",
                "-gpu",
                "software",
                "-feature",
                "-Vulkan",
                "-memory",
                "2048",
                "-cores",
                "2",
            ]
            if HOSTED
            else []
        )
        env = {**os.environ, "ANDROID_AVD_HOME": str(ROOT / "avds"), "ANDROID_HOME": str(SDK)}
        logfile = (ROOT / "studio" / "emulator.log").open("w" if HOSTED else "a")
        try:
            self.device = subprocess.Popen(
                [
                    str(SDK / "emulator/emulator"),
                    "-avd",
                    AVD,
                    "-port",
                    "5590",
                    "-no-snapshot",
                    "-no-audio",
                    "-no-boot-anim",
                    "-no-window",
                    *flags,
                ],
                env=env,
                stdout=logfile,
                stderr=logfile,
            )
        finally:
            logfile.close()
        try:
            for _ in range(180 if HOSTED else 90):
                if self.device.poll() is not None:
                    raise RuntimeError(
                        f"Emulator exited with status {self.device.returncode}; see emulator.log"
                    )
                if (
                    self.dedicated()
                    and self.adb("shell", "getprop", "sys.boot_completed").stdout.strip() == "1"
                ):
                    return
                time.sleep(2)
            raise RuntimeError("Emulator boot timed out")
        except Exception:
            self.stop_device()
            raise

    def stop_device(self):
        self.active_app = None
        self.recorder = None
        if self.device and self.device.poll() is None:
            if self.dedicated():
                self.adb("emu", "kill", timeout=10)
            try:
                self.device.wait(timeout=12)
            except subprocess.TimeoutExpired:
                self.device.terminate()
                self.device.wait(timeout=10)
        self.device = None

    def stop_proxy(self, drain=False):
        if self.proxy:
            proxy = self.proxy
            try:
                if drain:
                    if not proxy.drain():
                        raise RuntimeError("Timed out draining in-flight proxy requests")
                else:
                    proxy.shutdown()
            finally:
                proxy.server_close()
                self.proxy = None
        if self.lab and self.lab.poll() is None:
            self.lab.send_signal(signal.SIGINT)
            try:
                self.lab.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.lab.terminate()
                self.lab.wait(timeout=10)
        self.lab = None
        self.mode = None

    def stop(self):
        self.stop_proxy()
        self.stop_device()

    def launch(self, component):
        self.check()
        if not self.owns():
            raise RuntimeError("Start the Studio-owned emulator first")
        if not re.fullmatch(r"[A-Za-z][\w.]+/[A-Za-z.][\w.\$]+", component):
            raise ValueError("Use package/activity format")
        p = self.adb("shell", "am", "start", "-W", "-n", component)
        if p.returncode or "Error:" in p.stdout:
            raise RuntimeError("App activity could not start")

    def install(self, ident):
        self.check()
        if not self.owns():
            raise RuntimeError("Start the Studio-owned emulator first")
        if self.recorder:
            raise RuntimeError("Stop recording before installing")
        meta, p = get_upload(UPLOADS, ident)
        out = self.adb("install", "-r", str(p), timeout=180)
        if out.returncode or "Success" not in out.stdout:
            raise RuntimeError("APK install failed (check Android version, ABI and signature)")
        self.message = "APK installed: " + meta["package"]
        if meta["activity"]:
            self.launch(meta["activity"])
            self.message = "Installed and launched " + meta["label"]
        self.active_app = {k: meta[k] for k in ("package", "sha256", "activity")}

    def restart_app(self):
        self.foreground()
        if self.recorder:
            raise RuntimeError("Stop recording before restarting")
        if self.mode:
            raise RuntimeError("Save/stop current proxy session before restarting")
        if not self.active_app["activity"]:
            raise RuntimeError("No launch activity")
        p = self.adb("shell", "am", "force-stop", self.active_app["package"])
        if p.returncode:
            raise RuntimeError("App restart failed")
        self.launch(self.active_app["activity"])
        self.message = "App restarted. Reset test backend independently if needed."

    def foreground(self):
        if not self.active_app:
            raise RuntimeError("Install and launch an uploaded APK first")
        self.check()
        if not self.owns():
            raise RuntimeError("No Studio-owned emulator")
        raw = self.adb("shell", "dumpsys", "activity", "activities", timeout=10).stdout
        resumed = [
            line
            for line in raw.splitlines()
            if ("mResumedActivity" in line or "topResumedActivity" in line)
        ]
        if not any(
            re.search(r"\b" + re.escape(self.active_app["package"]) + r"/", line)
            for line in resumed
        ):
            raise RuntimeError(
                "Uploaded app is not in the foreground; restore the app before continuing"
            )
        return True

    def input_action(self, action, args, record=True):
        if record and self.recorder:
            self.recorder.check_limit()
            self.foreground()
        else:
            self.check()
            if not self.owns():
                raise RuntimeError("No owned emulator")
        if action == "tap":
            x, y = int(args["x"]), int(args["y"])
            if not 0 <= x <= 4096 or not 0 <= y <= 4096:
                raise ValueError("Invalid coordinates")
            arguments = ("shell", "input", "tap", str(x), str(y))
            args = {"x": x, "y": y}
        elif action == "text":
            value = args.get("text", "")
            if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9 .,_@:-]{1,120}", value):
                raise ValueError("Use up to 120 simple ASCII characters")
            arguments = ("shell", "input", "text", value.replace(" ", "%s"))
            args = {"text": value}
        elif action == "back":
            arguments = ("shell", "input", "keyevent", "KEYCODE_BACK")
            args = {}
        else:
            raise ValueError("Unsupported input")
        if self.adb(*arguments).returncode:
            raise RuntimeError("Android input failed")
        if record and self.recorder:
            self.recorder.add(action, args)

    def start_recording(self):
        self.foreground()
        if self.recorder:
            raise RuntimeError("Already recording")
        if self.mode != "manual" or not self.trace or self.trace.target[0]:
            raise RuntimeError("Start a clean capture (no fault) before recording")
        with self.trace.lock:
            offset = len(self.trace.events)
        self.recorder = Recorder(dict(self.active_app), offset)
        self.message = "Recording test actions. Use the device view. Do not enter credentials."

    def end_recording(self):
        if not self.recorder or not self.trace:
            raise RuntimeError("No active recording")
        with self.trace.lock:
            events = list(self.trace.events)
        d = self.recorder.save(JOURNEYS, events)
        self.recorder = None
        self.message = (
            f"Saved {len(d['steps'])} actions and {len(d['candidates'])} mutation candidates."
        )

    def replay(self, cfg):
        d = load_journey(JOURNEYS, cfg["id"])
        if cfg.get("reset_confirmed") is not True:
            raise ValueError(
                "Reset app and test backend to the recording's starting state before replay"
            )
        if self.active_app != d["app"]:
            raise RuntimeError("Install and launch the exact recorded APK first")
        self.foreground()
        if self.recorder:
            raise RuntimeError("Stop recording before replay")
        if self.mode:
            raise RuntimeError("Save current proxy trace before replay")
        mode = cfg.get("mode")
        if mode == "clean":
            cfg["method"] = None
            cfg["path"] = None
            cfg["occurrence"] = 1
        elif mode == "fault":
            index = int(cfg["candidate"])
            if not 0 <= index < len(d["candidates"]):
                raise ValueError("Choose discovered fault target")
            cfg.update(d["candidates"][index])
        else:
            raise ValueError("Choose clean or fault replay")
        self.manual(cfg)
        try:
            started = time.monotonic()
            for step in d["steps"]:
                if time.monotonic() - started > 180:
                    raise RuntimeError("Replay timed out")
                time.sleep(step["delay"])
                self.foreground()
                self.input_action(step["action"], step["args"], record=False)
            time.sleep(3)
            self.foreground()
            extra = {"journey_id": d["id"], "journey_mode": mode, "steps_executed": len(d["steps"])}
            if cfg.get("showcase_build") in ("buggy", "fixed"):
                extra.update(
                    showcase_build=cfg["showcase_build"], showcase_mode=mode, showcase_capture=True
                )
            self.manual_report(extra=extra)
        except Exception:
            self.stop_proxy()
            raise

    def manual(self, cfg):
        self.check()
        if not self.owns():
            raise RuntimeError("Start the Studio-owned emulator first")
        upstream = int(cfg["upstream"])
        if not 1024 <= upstream <= 65535 or upstream in {PORT, PROXY, 5037, 5590}:
            raise ValueError("Choose a separate local test-server port above 1023")
        method = cfg.get("method") or None
        path = cfg.get("path") or None
        occurrence = int(cfg.get("occurrence", 1))
        if not 1 <= occurrence <= 100:
            raise ValueError("Occurrence must be 1–100")
        if method and (
            method not in MUTATIONS
            or not path
            or not path.startswith("/")
            or any(c in path for c in "?#")
        ):
            raise ValueError("Choose a mutation and exact path, no query")
        if self.recorder:
            raise RuntimeError("Stop recording before changing proxy")
        self.stop_proxy()
        self.trace = Trace(method, path, occurrence)
        self.oracle = None
        if cfg.get("oracle_path"):
            endpoint = cfg["oracle_path"]
            if not re.fullmatch(r"/[a-zA-Z0-9_./-]{0,200}", endpoint) or endpoint.startswith("//"):
                raise ValueError("Use a local read-only GET path, no query")
            key = cfg.get("oracle_field", "")
            value = cfg.get("oracle_value", "")
            if key and not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", key):
                raise ValueError("Invalid filter field")
            expected = int(cfg.get("expected_delta", 1))
            if not 0 <= expected <= 10000:
                raise ValueError("Expected delta must be 0–10000")
            config = {
                "port": upstream,
                "path": endpoint,
                "list_key": cfg.get("list_key", ""),
                "field": key,
                "value": value,
                "expected_delta": expected,
            }
            before = self.read_oracle(config)
            self.oracle = {**config, "before": before}

        self.proxy = make_proxy(
            upstream, self.trace, PROXY, keep_alive=cfg.get("keep_alive") is True
        )
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()
        self.mode = "manual"
        self.report = None
        self.message = "Proxy listening. Configure your debug app endpoint to http://10.0.2.2:18777, then perform one action."

    def read_oracle(self, cfg):
        """Direct local GET only. The only captured value is a filtered row count."""
        conn = http.client.HTTPConnection("127.0.0.1", cfg["port"], timeout=5)
        try:
            conn.request("GET", cfg["path"], headers={"Accept": "application/json"})
            response = conn.getresponse()
            payload = response.read(2 * 1024 * 1024 + 1)
            if response.status != 200 or len(payload) > 2 * 1024 * 1024:
                raise RuntimeError("Oracle GET did not return a bounded JSON response")
            rows = json.loads(payload)
            for key in filter(None, cfg["list_key"].split(".")):
                rows = rows[key]
            if not isinstance(rows, list):
                raise ValueError("Oracle must return a JSON array, or configure its list key")
            if cfg["field"]:
                rows = [
                    row
                    for row in rows
                    if isinstance(row, dict)
                    and str(row.get(cfg["field"])) == cfg["value"]
                    and cfg["field"] in row
                ]
            return len(rows)
        finally:
            conn.close()

    def demo(self, cfg):
        mode = cfg.get("mode")
        if mode not in {"baseline", "fault"}:
            raise ValueError("Choose clean or fault")
        if self.recorder:
            raise RuntimeError("Stop recording before running demo")
        self.stop_proxy()
        self.start_device()
        self.check()
        try:
            # The existing upstream app and synthetic server are the only automated adapter.
            self.mode = "grocy"
            self.report = None
            self.trace = None
            (LAB / "grocy-live-trace.json").write_text(json.dumps({"events": [], "fired": False}))
            (LAB / "arm.json").write_text(
                json.dumps(
                    {
                        "id": uuid.uuid4().hex,
                        "method": None,
                        "path": "/api/objects/shopping_list",
                        "occurrence": 1,
                    }
                )
            )
            logfile = (ROOT / "studio" / "grocy.log").open("w")
            try:
                self.lab = subprocess.Popen(
                    [sys.executable, str(LAB / "grocy_lab.py")],
                    cwd=LAB,
                    stdout=logfile,
                    stderr=logfile,
                )
            finally:
                logfile.close()
            for _ in range(60):
                if self.lab.poll() is not None:
                    raise RuntimeError("Local Grocy server failed")
                if "Ready:" in (ROOT / "studio" / "grocy.log").read_text():
                    break
                time.sleep(1)
            else:
                raise RuntimeError("Local Grocy readiness timed out")
            self.launch("com.patrickzedler.grocy/com.patrickzedler.grocy.apps.shared.MainActivity")
            time.sleep(4)
            note = "synclab-studio-" + uuid.uuid4().hex[:10]
            p = subprocess.run(
                [sys.executable, str(LAB / "grocy_trial.py"), mode, note],
                cwd=LAB,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if p.returncode:
                raise RuntimeError(
                    "Grocy adapter failed; check that the test app is logged in and on Home"
                )
            path = LAB / "independent-results" / (note + ".json")
            data = json.loads(path.read_text())
            # Only local synthetic evidence. No response bodies or API keys.
            safe = {k: v for k, v in data.items() if k != "ui_labels"}
            safe["id"] = note
            safe["kind"] = "independent_app"
            safe["evidence"] = "direct_backend_count"
            self.report = safe
            OUTPUT.mkdir(exist_ok=True)
            (OUTPUT / (note + ".json")).write_text(json.dumps(safe, indent=2))
            self.message = (
                f"Completed: {data['verdict']}; backend stored {data['after']['count']} row(s)."
            )
        finally:
            self.stop_proxy()
            self.stop_device()

    def manual_report(self, extra=None):
        if self.recorder:
            raise RuntimeError("Stop recording and save the journey first")
        if self.mode != "manual" or not self.trace:
            raise RuntimeError("No manual proxy session")
        with self.trace.lock:
            events = list(self.trace.events)
            fired = self.trace.fired
        # Never pretend a retry proves duplicate durable state.
        key = "manual-" + uuid.uuid4().hex[:12]
        identical = []
        seen = set()
        for e in events:
            if e["method"] not in MUTATIONS:
                continue
            signature = (e["method"], e["path"], e["request_sha256"])
            if signature in seen:
                identical.append(e["seq"])
            seen.add(signature)
        self.report = {
            "id": key,
            "kind": "manual_trace",
            "verdict": "inconclusive",
            "evidence": "network_only",
            "fault_fired": fired,
            "post_events": events,
            "identical_repeat_events": identical,
            "reason": "No independent backend assertion configured. Duplicate requests are not proof of duplicate writes.",
        }
        if self.oracle:
            try:
                after = self.read_oracle(self.oracle)
                before = self.oracle["before"]
                delta = after - before
                expected = self.oracle["expected_delta"]
                self.report.update(
                    evidence="direct_backend_count",
                    assertion={
                        "before": before,
                        "after": after,
                        "delta": delta,
                        "expected_delta": expected,
                    },
                )
                with self.trace.lock:
                    planned = self.trace.target[0] is not None
                mutation = any(
                    e["method"] in MUTATIONS and 200 <= e["upstream_status"] < 300 for e in events
                )
                if not mutation or (planned and not fired):
                    self.report["reason"] = "Expected mutation or planned fault did not occur."
                else:
                    self.report["verdict"] = "pass" if delta == expected else "assertion_failed"
                    self.report["reason"] = (
                        "User-defined direct backend count delta compared with expected delta. One intended app action must be performed by the developer."
                    )
            except Exception:
                self.report["reason"] = "Independent backend check failed; result is inconclusive."
        if extra:
            self.report.update(extra)
        OUTPUT.mkdir(exist_ok=True)
        (OUTPUT / (key + ".json")).write_text(json.dumps(self.report, indent=2))
        self.stop_proxy()
        self.message = "Trace saved: " + self.report["verdict"]

    def screen(self):
        self.check()
        if not self.owns():
            raise RuntimeError("No Studio-owned emulator")
        p = subprocess.run(
            [str(ADB), "-s", SERIAL, "exec-out", "screencap", "-p"], capture_output=True, timeout=10
        )
        if p.returncode:
            raise RuntimeError("Screenshot failed")
        return p.stdout

    def saved_journeys(self):
        return journey_history(JOURNEYS)

    def status(self):
        events = []
        if self.mode == "manual" and self.trace:
            with self.trace.lock:
                events = list(self.trace.events[-100:])
        elif self.mode == "grocy":
            try:
                events = json.loads((LAB / "grocy-live-trace.json").read_text())["events"][-100:]
            except (OSError, ValueError):
                pass
        history = []
        for file in sorted(OUTPUT.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[
            :50
        ]:
            try:
                r = json.loads(file.read_text())
                history.append({"id": r["id"], "verdict": r["verdict"], "kind": r["kind"]})
            except (OSError, ValueError, KeyError):
                pass
        return {
            "busy": self.busy,
            "hosted": HOSTED,
            "sessions": QUEUE.recent() if QUEUE else [],
            "message": self.message,
            "device": bool(self.device and self.device.poll() is None),
            "mode": self.mode,
            "events": events,
            "report": self.report,
            "history": history,
            "uploads": list_uploads(UPLOADS),
            "active_app": self.active_app,
            "recording": len(self.recorder.steps) if self.recorder else None,
            "journeys": journey_history(JOURNEYS),
            "fixture_ready": showcase.ready(),
            "grocy_ready": (LAB / "local-test-key").is_file() and (LAB / "runtime/php").is_file(),
            "showcase": self.showcase_summary,
        }

    def task(self, name, fn):
        with self.lock:
            if self.busy:
                raise RuntimeError("A test or device operation is running")
            self.busy = True
            self.message = name

        def work():
            try:
                fn()
            except Exception as ex:
                self.message = str(ex)[:300]
            finally:
                with self.lock:
                    self.busy = False

        self.job = threading.Thread(target=work, daemon=True)
        self.job.start()


ST = Studio()
TOKEN = secrets.token_hex(24)


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, obj, code=200, mime="application/json"):
        data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def host_ok(self):
        return self.headers.get("Host") == f"127.0.0.1:{PORT}"

    def do_GET(self):
        if not self.host_ok():
            return self.send({"error": "Invalid host"}, 403)
        path = urlsplit(self.path).path
        try:
            asset = get_frontend_asset(path)
            if asset is not None:
                body, status, mime = asset
                self.send(body, status, mime)
            elif path == "/favicon.ico":
                self.send(b"", 204, "image/x-icon")
            elif path == "/api/status":
                self.send({**ST.status(), "token": TOKEN})
            elif path == "/api/screen":
                if ST.busy:
                    raise RuntimeError("Device busy")
                self.send(ST.screen(), mime="image/png")
            elif path.startswith("/api/evidence/"):
                filename = path.split("/")[-1]
                if re.fullmatch(r"synclab-studio-[a-f0-9]{10}-(input|after)\.png", filename):
                    source = LAB / "independent-results" / filename
                elif re.fullmatch(r"manual-[a-f0-9]{12}-(input|after)\.png", filename):
                    source = OUTPUT / filename
                else:
                    raise ValueError("Invalid evidence")
                self.send(source.read_bytes(), mime="image/png")
            elif path.startswith("/api/report/"):
                ident = path.split("/")[-1]
                if not re.fullmatch(r"(synclab-studio-[a-f0-9]{10}|manual-[a-f0-9]{12})", ident):
                    raise ValueError("Invalid report")
                self.send((OUTPUT / (ident + ".json")).read_bytes())
            else:
                self.send({"error": "Not found"}, 404)
        except Exception as e:
            self.send({"error": str(e)[:200]}, 400)

    def do_POST(self):
        if (
            not self.host_ok()
            or self.headers.get("X-SyncLab-Token") != TOKEN
            or self.headers.get("Origin") not in (None, f"http://127.0.0.1:{PORT}")
        ):
            return self.send({"error": "Local authorization required"}, 403)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            action = urlsplit(self.path).path
            if action == "/api/upload":
                if self.headers.get("Content-Type") != "application/vnd.android.package-archive":
                    raise ValueError("Upload a single APK")
                if self.headers.get("Transfer-Encoding"):
                    raise ValueError("Chunked uploads unsupported")
                self.connection.settimeout(60)
                with ST.lock:
                    if ST.busy:
                        raise RuntimeError("Wait for the current operation")
                    ST.busy = True
                try:
                    meta = store_upload(
                        self.rfile, n, self.headers.get("X-APK-Filename", "app.apk"), UPLOADS, SDK
                    )
                    ST.message = "APK inspected. Start emulator, then install and launch."
                    return self.send(meta, 201)
                finally:
                    with ST.lock:
                        ST.busy = False
            if not 0 < n <= (65536 if action == "/api/rtc/offer" else 8192):
                raise ValueError("Invalid request")
            d = json.loads(self.rfile.read(n))
            action = urlsplit(self.path).path
            if HOSTED and action in {
                "/api/device/start",
                "/api/install",
                "/api/showcase",
                "/api/demo",
            }:
                raise ValueError("Hosted mode uses queued APK sessions")
            if action == "/api/session/enqueue" and QUEUE:
                with ST.lock:
                    get_upload(UPLOADS, d["id"])
                    ident = QUEUE.enqueue(d["id"])
                return self.send({"id": ident}, 202)
            elif action == "/api/session/cancel" and QUEUE:
                QUEUE.cancel(d["id"])
            elif action == "/api/rtc/offer" and PREVIEW:
                if ST.busy:
                    raise RuntimeError("Device busy")
                return self.send(PREVIEW.answer(d))
            elif action == "/api/device/start":
                ST.task(
                    "Booting dedicated emulator…",
                    lambda: (
                        ST.start_device(),
                        setattr(ST, "message", "Dedicated emulator ready."),
                    ),
                )
            elif action == "/api/device/stop":
                ST.task(
                    "Stopping owned session…",
                    WORKER.end
                    if WORKER
                    else lambda: (ST.stop(), setattr(ST, "message", "Stopped.")),
                )
            elif action == "/api/app/restart":
                ST.task("Restarting uploaded app…", ST.restart_app)
            elif action == "/api/install":
                ST.task("Installing uploaded APK…", lambda: ST.install(d["id"]))
            elif action == "/api/upload/delete":
                with ST.lock:
                    if ST.busy:
                        raise RuntimeError("Wait for current operation")
                    if QUEUE and QUEUE.references(d["id"]):
                        raise ValueError("APK is referenced by an active or waiting session")
                    delete_upload(UPLOADS, d["id"])
            elif action == "/api/launch":
                ST.task(
                    "Launching activity…",
                    lambda: (ST.launch(d["component"]), setattr(ST, "message", "App launched.")),
                )
            elif action == "/api/manual/start":
                ST.task("Starting local fault proxy…", lambda: ST.manual(d))
            elif action == "/api/manual/save":
                ST.task("Saving trace…", ST.manual_report)
            elif action == "/api/showcase":
                ST.task(
                    "Starting synthetic comparison…",
                    lambda: showcase.compare(ST, UPLOADS, OUTPUT, SDK),
                )
            elif action == "/api/demo":
                ST.task("Running real Grocy Android test…", lambda: ST.demo(d))
            elif action == "/api/record/start":
                with ST.lock:
                    if ST.busy:
                        raise RuntimeError("Device busy")
                    ST.start_recording()
            elif action == "/api/record/save":
                with ST.lock:
                    if ST.busy:
                        raise RuntimeError("Device busy")
                    ST.end_recording()
            elif action == "/api/replay":
                ST.task("Replaying recorded journey…", lambda: ST.replay(d))
            elif action in {"/api/tap", "/api/text", "/api/back"}:
                with ST.lock:
                    if ST.busy:
                        raise RuntimeError("Device busy")
                    ST.input_action(action.split("/")[-1], d)
            else:
                return self.send({"error": "Not found"}, 404)
            self.send({"accepted": True}, 202)
        except Exception as e:
            self.send({"error": str(e)[:200]}, 400)


if __name__ == "__main__":
    OUTPUT.mkdir(exist_ok=True)
    stop_worker = threading.Event()
    if HOSTED:
        from rtc import Preview

        QUEUE = SessionQueue(OUTPUT.parent / "sessions.sqlite")
        WORKER = SessionWorker(ST, QUEUE)
        PREVIEW = Preview(ST, QUEUE)

        def poll_queue():
            while not stop_worker.wait(0.5):
                try:
                    WORKER.tick()
                except Exception as exc:
                    ST.message = str(exc)[:200]

        worker_thread = threading.Thread(target=poll_queue, daemon=True)
        worker_thread.start()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    print(f"SyncLab Studio: http://127.0.0.1:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_worker.set()
        if HOSTED:
            worker_thread.join(timeout=5)
            PREVIEW.close()
        server.server_close()
        if ST.job and ST.job.is_alive():
            ST.job.join(timeout=180)
        ST.stop()
