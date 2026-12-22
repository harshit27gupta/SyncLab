"""Optional Chromium smoke test against the actual Studio HTTP handler.

Run after npm run build. Requires Python Playwright and its Chromium binary.
The test uses temporary synthetic report JSON only, never a running emulator.
"""

import http.server
import json
import os
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "studio"))
import server  # noqa: E402


def synthetic_report(identifier, endpoint, verdict):
    return {
        "id": identifier,
        "kind": "manual_trace",
        "verdict": verdict,
        "fault_fired": True,
        "post_events": [
            {
                "seq": 1,
                "method": "POST",
                "path": endpoint,
                "upstream_status": 200,
                "action": "withheld_2xx",
            }
        ],
        "assertion": {"before": 0, "after": 1, "delta": 1, "expected_delta": 1},
    }


def run():
    with TemporaryDirectory() as directory:
        reports = Path(directory)
        server.OUTPUT = reports
        server.UPLOADS = reports / "uploads"
        server.JOURNEYS = reports / "journeys"
        historical = synthetic_report("manual-aaaaaaaaaaaa", "/test-history", "pass")
        latest = synthetic_report("manual-bbbbbbbbbbbb", "/test-latest", "assertion_failed")
        for report in (historical, latest):
            (reports / (report["id"] + ".json")).write_text(json.dumps(report))
        server.ST.report = latest

        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        server.PORT = httpd.server_port
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    executable_path=os.environ.get("SYNCLAB_CHROMIUM"), args=["--no-sandbox"]
                )
                page = browser.new_page(viewport={"width": 1440, "height": 1100})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                response = page.goto(f"http://127.0.0.1:{server.PORT}")
                assert response.status == 200
                page.get_by_text("Local engine ready", exact=True).wait_for(timeout=15000)
                assert page.get_by_role("button", name="Start emulator").is_enabled()
                assert page.get_by_role("button", name="Install & launch").is_disabled()
                page.get_by_text("/test-latest", exact=True).wait_for(timeout=10000)

                page.get_by_label("Saved runs").select_option(historical["id"])
                page.get_by_text("/test-history", exact=True).wait_for(timeout=10000)
                assert page.get_by_text("/test-latest", exact=True).count() == 0
                assert page.get_by_text("PASS", exact=True).is_visible()

                page.get_by_label("Saved runs").select_option("")
                page.get_by_text("/test-latest", exact=True).wait_for(timeout=10000)
                assert not errors, errors
                browser.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
    print("Studio HTTP handler + React Chromium smoke: PASS")


if __name__ == "__main__":
    run()
