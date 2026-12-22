"""ADB helpers scoped solely to the dedicated SyncLab Android emulator."""

import argparse
import pathlib
import re
import subprocess
import time
import xml.etree.ElementTree as ET

ADB = str(pathlib.Path.home() / "Library/Android/sdk/platform-tools/adb")
SERIAL = "emulator-5590"
ROOT = pathlib.Path(__file__).resolve().parent


def adb(*a, check=True):
    return subprocess.run(
        [ADB, "-s", SERIAL, *map(str, a)], capture_output=True, check=check, text=True
    ).stdout.strip()


def check_device():
    if adb("emu", "avd", "name").splitlines()[0] != "SyncLab_Test_API30":
        raise RuntimeError("Not dedicated SyncLab AVD")
    if adb("shell", "getprop", "sys.boot_completed") != "1":
        raise RuntimeError("Emulator not ready")


def nodes():
    adb("shell", "uiautomator", "dump", "/sdcard/synclab_ui.xml")
    raw = adb("shell", "cat", "/sdcard/synclab_ui.xml")
    return list(ET.fromstring(raw).iter("node"))


def label(n):
    return n.attrib.get("text", "") or n.attrib.get("content-desc", "")


def center(n):
    x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.attrib["bounds"]))
    return (x1 + x2) // 2, (y1 + y2) // 2


def dump():
    for n in nodes():
        text = label(n)
        if text:
            if len(text) == 64 and all(c in "0123456789abcdef" for c in text):
                text = "<test-key-redacted>"
            print(
                text,
                n.attrib.get("class"),
                n.attrib.get("bounds"),
                "clickable=" + n.attrib.get("clickable", ""),
            )


def tap(label_text, substring=False, nth=0):
    candidates = [
        n
        for n in nodes()
        if (
            label_text.lower() in label(n).lower()
            if substring
            else label(n).lower() == label_text.lower()
        )
    ]
    if len(candidates) <= nth:
        raise RuntimeError("Missing UI label: " + label_text)
    adb("shell", "input", "tap", *center(candidates[nth]))
    time.sleep(0.4)


def tap_xy(x, y):
    adb("shell", "input", "tap", x, y)
    time.sleep(0.3)


def text(s):
    adb("shell", "input", "text", s.replace(" ", "%s"))


def screenshot(path):
    p = subprocess.run(
        [ADB, "-s", SERIAL, "exec-out", "screencap", "-p"], capture_output=True, check=True
    )
    pathlib.Path(path).write_bytes(p.stdout)


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "action", choices=["dump", "tap", "xy", "text", "key", "screenshot", "swipe", "back"]
    )
    p.add_argument("args", nargs="*")
    a = p.parse_args()
    check_device()
    if a.action == "dump":
        dump()
    elif a.action == "tap":
        tap(a.args[0], False, int(a.args[1]) if len(a.args) > 1 else 0)
    elif a.action == "xy":
        tap_xy(*map(int, a.args))
    elif a.action == "text":
        text(a.args[0])
    elif a.action == "key":
        text((ROOT / "local-test-key").read_text().strip())
    elif a.action == "screenshot":
        screenshot(a.args[0])
    elif a.action == "swipe":
        adb("shell", "input", "swipe", *a.args)
    elif a.action == "back":
        adb("shell", "input", "keyevent", "KEYCODE_BACK")


if __name__ == "__main__":
    main()
