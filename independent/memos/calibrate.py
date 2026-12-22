"""Calibrate SyncLab against an unmodified Memos server (not Android evidence)."""

import argparse
import http.client
import json
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from loopback_proxy import Trace, make_proxy


def request(port, method, path, body=None, token=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        connection.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = connection.getresponse()
        payload = response.read()
        if not 200 <= response.status < 300:
            raise RuntimeError(f"{method} {path}: HTTP {response.status}")
        return json.loads(payload or b"{}")
    finally:
        connection.close()


def matching(port, token, content):
    rows = request(port, "GET", "/api/memos?pageSize=100", token=token)
    if rows.get("nextPageToken"):
        raise RuntimeError("Unexpected pagination in disposable fixture")
    return [row["name"] for row in rows.get("memos", []) if row.get("content") == content]


def calibrate(binary, port):
    with tempfile.TemporaryDirectory(prefix="synclab-memos-") as directory:
        path = Path(directory)
        config = path / "config"
        data = path / "data"
        config.mkdir()
        data.mkdir()
        password = secrets.token_urlsafe(24)
        bootstrap = {
            "users": [
                {
                    "name": "users/synclab",
                    "username": "synclab",
                    "role": "ADMIN",
                    "password": password,
                }
            ]
        }
        (config / "bootstrap.json").write_text(json.dumps(bootstrap))
        with (path / "memos.log").open("w") as log:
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
                        raise RuntimeError("Memos server exited during boot")
                    try:
                        session = request(
                            port,
                            "POST",
                            "/api/auth/signin",
                            {"passwordCredentials": {"username": "synclab", "password": password}},
                        )
                        break
                    except (ConnectionError, OSError):
                        time.sleep(0.5)
                else:
                    raise RuntimeError("Memos boot timeout")
                # Validate the same personal access token flow the Android adapter uses.
                access = session["accessToken"]
                issued = request(
                    port,
                    "POST",
                    "/api/users/synclab/personalAccessTokens",
                    {"personalAccessToken": {"description": "Disposable SyncLab calibration"}},
                    access,
                )
                token = issued["token"]
                if not token.startswith("memos_pat_"):
                    raise RuntimeError("Expected a personal access token")
                outcomes = []
                for mode in ("clean", "fault"):
                    trace = Trace("POST", "/api/memos" if mode == "fault" else "/__never__", 1)
                    proxy = make_proxy(port, trace)
                    thread = threading.Thread(target=proxy.serve_forever, daemon=True)
                    thread.start()
                    try:
                        content = f"SyncLab calibration {mode} {secrets.token_hex(6)}"
                        body = {"content": content, "visibility": "PRIVATE"}
                        before = matching(port, token, content)
                        if before:
                            raise RuntimeError("Unexpected preexisting note")
                        lost_response = False
                        try:
                            request(proxy.server_port, "POST", "/api/memos", body, token)
                        except http.client.RemoteDisconnected:
                            lost_response = True
                        after_first = matching(port, token, content)
                        if mode == "fault" and lost_response:
                            request(proxy.server_port, "POST", "/api/memos", body, token)
                        after_retry = matching(port, token, content)
                        outcomes.append(
                            {
                                "mode": mode,
                                "before": len(before),
                                "after_first": len(after_first),
                                "after_retry": len(after_retry),
                                "response_lost": lost_response,
                                "fault_fired": trace.fired,
                                "events": trace.events,
                            }
                        )
                    finally:
                        proxy.shutdown()
                        proxy.server_close()
                        thread.join()
                return {
                    "kind": "server-only calibration",
                    "app_ui_executed": False,
                    "trials": outcomes,
                }
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--port", type=int, default=5230)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = calibrate(args.binary.resolve(), args.port)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
