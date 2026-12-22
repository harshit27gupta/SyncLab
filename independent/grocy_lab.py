"""Host-side Grocy lab on localhost. Arm faults using a local control file only."""

import argparse
import json

from grocy_calibrate import ROOT, launch, stop, wait_url
from loopback_proxy import Trace, make_proxy


class LabTrace(Trace):
    def __init__(self):
        super().__init__()
        self.command = ROOT / "arm.json"
        self.report = ROOT / "grocy-live-trace.json"
        self.arm_id = None

    def completed(self, method, path, status, fingerprint):
        # No HTTP control endpoint. Only our local test runner can arm a fault.
        if self.command.exists():
            try:
                cfg = json.loads(self.command.read_text())
                if cfg["id"] != self.arm_id:
                    candidate = Trace(cfg["method"], cfg["path"], cfg.get("occurrence", 1))
                    with self.lock:
                        self.target = candidate.target
                        self.occurrence = candidate.occurrence
                        self.successes = 0
                        self.fired = False
                        self.arm_id = cfg["id"]
            except (OSError, ValueError, KeyError):
                pass
        dropped = super().completed(method, path, status, fingerprint)
        with self.lock:
            tmp = self.report.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(
                    {"arm_id": self.arm_id, "fired": self.fired, "events": self.events}, indent=2
                )
            )
            tmp.replace(self.report)
        return dropped


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--backend", type=int, default=18776)
    a.add_argument("--proxy", type=int, default=18777)
    args = a.parse_args()
    key = (ROOT / "local-test-key").read_text().strip()
    backend = launch(args.backend)
    try:
        wait_url(f"http://127.0.0.1:{args.backend}/api/user", key)
        trace = LabTrace()
        proxy = make_proxy(args.backend, trace, args.proxy)
        print(f"Ready: Android emulator http://10.0.2.2:{args.proxy}", flush=True)
        # Short bounded requests, stop the command session to stop both services.
        try:
            proxy.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            proxy.server_close()
    finally:
        stop(backend)


if __name__ == "__main__":
    main()
