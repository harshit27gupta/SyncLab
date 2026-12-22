"""Run the owned synthetic checkout fixture through a real Android comparison.

The demo is deliberately separate from user-uploaded apps and never reuses a
developer's backend. Each comparison gets a fresh temporary SQLite database.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

from apk_upload import list_uploads, store_upload

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from network_acceptance import backend_handler, http_request, init_db, server

BUILDS = {
    name: ROOT / f"android/app/build/outputs/apk/{name}/debug/app-{name}-debug.apk"
    for name in ("buggy", "fixed")
}


def ready() -> bool:
    """Return whether both local fixture builds are present."""
    return all(path.is_file() for path in BUILDS.values())


def checkout_coordinates(studio) -> tuple[int, int]:
    """Locate the actual accessibility label, not an assumed tap location."""
    studio.adb("shell", "uiautomator", "dump", "/sdcard/synclab-showcase.xml")
    result = studio.adb("shell", "cat", "/sdcard/synclab-showcase.xml")
    for node in ET.fromstring(result.stdout).iter("node"):
        label = node.get("text") or node.get("content-desc") or ""
        if label.casefold() == "place order":
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", node.get("bounds", "")))
            return (x1 + x2) // 2, (y1 + y2) // 2
    raise RuntimeError("Fixture checkout button not found")


def fixture_upload(
    path: pathlib.Path, flavor: str, uploads: pathlib.Path, sdk: pathlib.Path
) -> dict:
    """Reuse a byte-identical upload or inspect the known fixture APK."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    for record in list_uploads(uploads):
        if record["sha256"] == digest:
            return record
    with path.open("rb") as stream:
        return store_upload(
            stream,
            path.stat().st_size,
            f"freshcart-{flavor}-studio.apk",
            uploads,
            sdk,
        )


def save_evidence(studio, output: pathlib.Path, before: bytes) -> dict:
    """Keep screenshot evidence associated with the corresponding report."""
    report = studio.report
    if not report or "assertion" not in report:
        raise RuntimeError("Fixture run did not produce independent backend evidence")
    report_id = report["id"]
    (output / f"{report_id}-input.png").write_bytes(before)
    (output / f"{report_id}-after.png").write_bytes(studio.screen())
    return {
        "id": report_id,
        "build": report["showcase_build"],
        "mode": report["showcase_mode"],
        "delta": report["assertion"]["delta"],
        "verdict": report["verdict"],
    }


def reset_fixture(port: int) -> None:
    if http_request(port, "POST", "/test/reset", {})[0] != 200:
        raise RuntimeError("Could not reset the isolated fixture database")


def compare(studio, uploads: pathlib.Path, output: pathlib.Path, sdk: pathlib.Path) -> None:
    """Run clean and fault comparisons, then stop the isolated environment."""
    if not ready():
        raise RuntimeError("Build both fixture APKs with -PstudioPort=18777 first")
    if studio.device or studio.mode or studio.recorder:
        raise RuntimeError("Stop the existing session before running the comparison")

    summary = []
    try:
        with tempfile.TemporaryDirectory(prefix="synclab-showcase-") as tmp:
            database = pathlib.Path(tmp) / "orders.sqlite"
            init_db(database)
            with server(backend_handler(database, True)) as port:
                studio.start_device()
                for flavor, path in BUILDS.items():
                    studio.message = f"{flavor.title()} build: preparing Android app"
                    app = fixture_upload(path, flavor, uploads, sdk)
                    studio.install(app["id"])
                    studio.restart_app()
                    time.sleep(1)

                    configuration = {
                        "upstream": port,
                        "method": "",
                        "path": "/orders",
                        "occurrence": 1,
                        "oracle_path": "/test/orders",
                        "list_key": "orders",
                        "expected_delta": 1,
                    }
                    studio.manual(configuration)
                    studio.start_recording()
                    before = studio.screen()
                    x, y = checkout_coordinates(studio)
                    studio.input_action("tap", {"x": x, "y": y})
                    time.sleep(4)
                    studio.end_recording()
                    journey = studio.saved_journeys()[0]
                    if not journey["candidates"]:
                        raise RuntimeError(
                            "No mutation observed. Rebuild both fixtures with -PstudioPort=18777."
                        )
                    studio.manual_report(
                        extra={
                            "showcase_build": flavor,
                            "showcase_mode": "clean",
                            "showcase_capture": True,
                        }
                    )
                    summary.append(save_evidence(studio, output, before))

                    reset_fixture(port)
                    studio.restart_app()
                    time.sleep(1)
                    before = studio.screen()
                    studio.message = f"{flavor.title()} build: replaying lost-response fault"
                    candidate = next(
                        index
                        for index, item in enumerate(journey["candidates"])
                        if item["method"] == "POST" and item["path"] == "/orders"
                    )
                    studio.replay(
                        {
                            **configuration,
                            "mode": "fault",
                            "id": journey["id"],
                            "candidate": candidate,
                            "reset_confirmed": True,
                            "showcase_build": flavor,
                        }
                    )
                    summary.append(save_evidence(studio, output, before))
                    if not studio.report["fault_fired"]:
                        raise RuntimeError("Expected fault did not fire")
                    reset_fixture(port)

                (output.parent / "showcase-summary.json").write_text(json.dumps(summary, indent=2))
                studio.showcase_summary = summary
                studio.message = "Comparison complete. Inspect the real backend outcomes."
    finally:
        studio.stop()
