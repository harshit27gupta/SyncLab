"""Local integration check against the Studio HTTP API and real synthetic APKs."""

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from network_acceptance import backend_handler, http_request, init_db, server

BASE = "http://127.0.0.1:18778"
SDK = pathlib.Path(os.environ.get("ANDROID_HOME", str(pathlib.Path.home() / "Library/Android/sdk")))
SERIAL = "emulator-5590"


def get(path):
    return json.load(urllib.request.urlopen(BASE + path, timeout=8))


def call(path, data, token):
    try:
        request = urllib.request.Request(
            BASE + path,
            json.dumps(data).encode(),
            {"Content-Type": "application/json", "X-SyncLab-Token": token},
        )
        return json.load(urllib.request.urlopen(request, timeout=15))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(exc.read().decode()) from exc


def idle():
    for _ in range(180):
        state = get("/api/status")
        if not state["busy"]:
            return state
        time.sleep(1)
    raise RuntimeError("Studio operation timed out")


def adb(*args):
    return subprocess.check_output(
        [str(SDK / "platform-tools/adb"), "-s", SERIAL, *args], text=True, timeout=20
    )


def checkout_coordinates():
    if adb("emu", "avd", "name").splitlines()[0] != "SyncLab_Test_API30":
        raise RuntimeError("Wrong emulator")
    adb("shell", "uiautomator", "dump", "/sdcard/synclab-studio-test.xml")
    for node in ET.fromstring(adb("shell", "cat", "/sdcard/synclab-studio-test.xml")).iter("node"):
        if (node.get("text") or node.get("content-desc") or "").casefold() == "place order":
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", node.get("bounds")))
            return {"x": (x1 + x2) // 2, "y": (y1 + y2) // 2}
    raise RuntimeError("Checkout control missing")


def upload(flavor, token):
    apk = ROOT / f"android/app/build/outputs/apk/{flavor}/debug/app-{flavor}-debug.apk"
    request = urllib.request.Request(
        BASE + "/api/upload",
        apk.read_bytes(),
        {
            "Content-Type": "application/vnd.android.package-archive",
            "X-SyncLab-Token": token,
            "X-APK-Filename": f"freshcart-{flavor}-studio.apk",
        },
    )
    return json.load(urllib.request.urlopen(request, timeout=60))


def verify_flavor(flavor, port, token):
    def post(path, data=None):
        return call(path, data or {}, token)

    apk = upload(flavor, token)
    cfg = {
        "upstream": port,
        "method": "",
        "path": "/orders",
        "occurrence": 1,
        "oracle_path": "/test/orders",
        "list_key": "orders",
        "expected_delta": 1,
    }
    post("/api/install", {"id": apk["id"]})
    assert idle()["active_app"]["sha256"] == apk["sha256"]
    post("/api/app/restart")
    assert "App restarted" in idle()["message"]
    time.sleep(1)
    post("/api/manual/start", cfg)
    assert idle()["mode"] == "manual"
    post("/api/record/start")
    post("/api/tap", checkout_coordinates())
    time.sleep(5)
    post("/api/record/save")
    journey = get("/api/status")["journeys"][0]
    assert journey["candidates"] == [{"method": "POST", "path": "/orders", "occurrence": 1}]
    post("/api/manual/save")
    assert idle()["report"]["verdict"] == "pass"
    for mode in ("clean", "fault"):
        assert http_request(port, "POST", "/test/reset", {})[0] == 200
        post("/api/app/restart")
        assert "App restarted" in idle()["message"]
        time.sleep(1)
        post(
            "/api/replay",
            {**cfg, "id": journey["id"], "mode": mode, "candidate": 0, "reset_confirmed": True},
        )
        report = idle()["report"]
        want = 2 if flavor == "buggy" and mode == "fault" else 1
        assert report["journey_id"] == journey["id"] and report["assertion"]["delta"] == want
        assert report["verdict"] == ("pass" if want == 1 else "assertion_failed")
        assert report["fault_fired"] == (mode == "fault")
        print(
            flavor, mode, report["verdict"], "persisted:", report["assertion"]["delta"], flush=True
        )
    # Isolated test database only; the next flavor starts empty.
    assert http_request(port, "POST", "/test/reset", {})[0] == 200


def main():
    initial = get("/api/status")
    token = initial["token"]
    if initial["busy"] or initial["device"] or initial["mode"]:
        raise RuntimeError("Start from an idle Studio with no active device")
    with tempfile.TemporaryDirectory(prefix="synclab-studio-e2e-") as tmp:
        db = pathlib.Path(tmp) / "orders.sqlite"
        init_db(db)
        with server(backend_handler(db, True)) as port:
            try:
                call("/api/device/start", {}, token)
                assert idle()["device"]
                for flavor in ("buggy", "fixed"):
                    verify_flavor(flavor, port, token)
            finally:
                call("/api/device/stop", {}, token)
                assert not idle()["device"]


if __name__ == "__main__":
    main()
