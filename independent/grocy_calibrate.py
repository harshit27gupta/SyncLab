"""Verify fault injection against an unmodified Grocy backend (not an app test)."""

import contextlib
import http.client
import json
import pathlib
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.request
import uuid

from loopback_proxy import Trace, make_proxy

ROOT = pathlib.Path(__file__).resolve().parent
PHP = ROOT / "runtime/php"
GROCY = ROOT / "runtime/grocy-4.4.2"


def wait_url(url, key=None):
    for _ in range(90):
        try:
            req = urllib.request.Request(url, headers={"GROCY-API-KEY": key} if key else {})
            with urllib.request.urlopen(req, timeout=2) as r:
                if r.status == 200:
                    return r.read()
        except (OSError, ValueError):
            time.sleep(1)
    raise RuntimeError("Grocy startup did not complete")


def api(port, key, method, path, obj=None):
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=15)) as conn:
        conn.request(
            method,
            path,
            json.dumps(obj) if obj is not None else None,
            {"Content-Type": "application/json", "GROCY-API-KEY": key},
        )
        r = conn.getresponse()
        payload = r.read()
        if r.status >= 300:
            raise RuntimeError(f"{method} {path}: HTTP {r.status}: {payload[:300]!r}")
        return json.loads(payload) if payload else None


def launch(port, mode=None):
    import os

    env = dict(os.environ)
    if mode:
        env["GROCY_MODE"] = mode
    else:
        env.pop("GROCY_MODE", None)
    log = open(ROOT / f"grocy-{port}.log", "a")
    # Sequential server is sufficient for calibration. No public binding.
    p = subprocess.Popen(
        [str(PHP), "-S", f"127.0.0.1:{port}", "-t", "public", "public/index.php"],
        cwd=GROCY,
        env=env,
        stdout=log,
        stderr=log,
    )
    log.close()
    return p


def stop(p):
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def free_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def seed_database():
    data = GROCY / "data"
    assert not (data / "grocy.db").exists(), "Refusing to overwrite previous database"
    if not (data / "config.php").exists():
        shutil.copyfile(GROCY / "config-dist.php", data / "config.php")
    port = free_port()
    p = launch(port, "demo")
    try:
        wait_url(f"http://127.0.0.1:{port}/")
    finally:
        stop(p)
    demo = data / "grocy_en.db"
    if not demo.exists():
        raise RuntimeError("Demo database not created")
    shutil.copyfile(demo, data / "grocy.db")
    storage = data / "storage/en"
    if storage.exists():
        for f in storage.iterdir():
            if f.is_file():
                shutil.copyfile(f, storage.parent / f.name)
            else:
                shutil.copytree(f, storage.parent / f.name, dirs_exist_ok=True)
    key = secrets.token_hex(32)
    with sqlite3.connect(data / "grocy.db") as db:
        db.execute(
            "INSERT INTO api_keys (api_key,user_id,expires) VALUES (?,1,?)",
            (key, "2999-12-31 23:59:59"),
        )
    (ROOT / "local-test-key").write_text(key)
    (ROOT / "local-test-key").chmod(0o600)
    return key


def main():
    keyfile = ROOT / "local-test-key"
    key = keyfile.read_text().strip() if keyfile.exists() else seed_database()
    port = free_port()
    p = launch(port)
    try:
        wait_url(f"http://127.0.0.1:{port}/api/user", key)
        info = api(port, key, "GET", "/api/system/info")
        lists = api(port, key, "GET", "/api/objects/shopping_lists")
        assert lists, "No seeded list"
        path = "/api/objects/shopping_list"
        results = []
        for mode in ("baseline", "lost_response"):
            note = "synclab-" + str(uuid.uuid4())
            body = {
                "shopping_list_id": int(lists[0]["id"]),
                "product_id": None,
                "amount": 1,
                "qu_id": None,
                "note": note,
            }
            trace = Trace("POST", path) if mode == "lost_response" else Trace()
            proxy = make_proxy(port, trace)
            t = threading.Thread(target=proxy.serve_forever, daemon=True)
            t.start()

            def count():
                return len([r for r in api(port, key, "GET", path) if r.get("note") == note])

            try:
                before = count()
                disconnected = False
                try:
                    api(proxy.server_port, key, "POST", path, body)
                except http.client.RemoteDisconnected:
                    disconnected = True
                after = count()
                if mode == "lost_response":
                    api(proxy.server_port, key, "POST", path, body)
                final = count()
                results.append(
                    {
                        "mode": mode,
                        "before": before,
                        "after_first": after,
                        "after_retry": final,
                        "disconnected": disconnected,
                        "fault_fired": trace.fired,
                        "events": trace.events,
                    }
                )
                assert before == 0 and after == 1
                assert final == (2 if mode == "lost_response" else 1)
                assert disconnected == (mode == "lost_response")
            finally:
                proxy.shutdown()
                proxy.server_close()
                t.join()
        report = {
            "scope": "Real Grocy backend and loopback proxy; scripted HTTP client, NOT Android app",
            "version": info.get("grocy_version", info.get("version")),
            "results": results,
            "passed": True,
        }
        (ROOT / "grocy-calibration.json").write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2))
    finally:
        stop(p)


if __name__ == "__main__":
    main()
