#!/usr/bin/env python3
"""SyncLab gate 0: real localhost HTTP + SQLite, no Android claims."""

import argparse
import contextlib
import datetime
import http.client
import http.server
import json
import pathlib
import socket
import sqlite3
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass

VERSION = "0.1"
HOST = "127.0.0.1"


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def http_request(port, method, path, payload=None, headers=None):
    conn = http.client.HTTPConnection(HOST, port, timeout=4)
    try:
        body = json.dumps(payload).encode() if payload is not None else None
        h = {"Content-Type": "application/json", **(headers or {})}
        conn.request(method, path, body, h)
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


class Events:
    def __init__(self):
        self.events = []
        self.lock = threading.Lock()
        self.start = time.monotonic_ns()

    def log(self, source, kind, **details):
        with self.lock:
            self.events.append(
                {
                    "seq": len(self.events) + 1,
                    "elapsed_ms": round((time.monotonic_ns() - self.start) / 1e6, 3),
                    "source": source,
                    "kind": kind,
                    **details,
                }
            )


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send_json(self, code, data):
        self.send_payload(code, json.dumps(data).encode())

    def send_payload(self, code, payload):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def read_json(self):
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or "{}")


def init_db(path):
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, intent TEXT NOT NULL, idem_key TEXT NOT NULL)"
        )
        conn.commit()


def backend_handler(db_path, dedup):
    class Backend(Handler):
        def do_POST(self):
            if self.path == "/test/reset":
                with sqlite3.connect(db_path) as conn:
                    conn.execute("DELETE FROM orders")
                self.send_json(200, {"reset": True})
                return
            if self.path != "/orders":
                self.send_json(404, {"error": "unknown route"})
                return
            data = self.read_json()
            key = self.headers.get("Idempotency-Key")
            intent = data.get("purchase_intent")
            if not key or not intent:
                self.send_json(400, {"error": "missing intent or key"})
                return
            with sqlite3.connect(db_path) as conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = (
                    conn.execute(
                        "SELECT id, intent FROM orders WHERE idem_key = ?", (key,)
                    ).fetchone()
                    if dedup
                    else None
                )
                if existing and existing[1] != intent:
                    self.send_json(409, {"error": "key reused with different intent"})
                    return
                if existing:
                    order_id, code = existing[0], 200
                else:
                    order_id, code = str(uuid.uuid4()), 201
                    conn.execute("INSERT INTO orders VALUES (?, ?, ?)", (order_id, intent, key))
                conn.commit()
            self.send_json(code, {"order_id": order_id})

        def do_GET(self):
            if self.path != "/test/orders":
                self.send_json(404, {"error": "unknown route"})
                return
            with sqlite3.connect(db_path) as conn:
                rows = conn.execute(
                    "SELECT id, intent, idem_key FROM orders ORDER BY rowid"
                ).fetchall()
            self.send_json(
                200,
                {
                    "orders": [
                        {"id": row[0], "purchase_intent": row[1], "idempotency_key": row[2]}
                        for row in rows
                    ]
                },
            )

    return Backend


@dataclass
class Fault:
    enabled: bool
    path: str = "/orders"
    fired: bool = False


def proxy_handler(backend_port, fault, events):
    class Proxy(Handler):
        def do_POST(self):
            body = self.read_json()
            key = self.headers.get("Idempotency-Key", "")
            events.log("proxy", "request", method="POST", path=self.path, key=key)
            status, payload = http_request(
                backend_port, "POST", self.path, body, {"Idempotency-Key": key}
            )
            events.log("proxy", "response_observed", status=status, path=self.path, key=key)
            # Read upstream response completely before withholding it from the downstream client.
            if (
                fault.enabled
                and not fault.fired
                and self.path == fault.path
                and 200 <= status < 300
            ):
                fault.fired = True
                events.log("proxy", "response_withheld", status=status, path=self.path, key=key)
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
                return
            events.log("proxy", "response_forwarded", status=status, path=self.path, key=key)
            self.send_payload(status, payload)

    return Proxy


@contextlib.contextmanager
def server(handler, port=0):
    srv = http.server.ThreadingHTTPServer((HOST, port), handler)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=2)


def client(proxy_port, build, intent, events):
    stable_key = str(uuid.uuid4())
    for n in range(1, 3):
        key = stable_key if (build == "fixed" or n == 1) else str(uuid.uuid4())
        events.log("client", "attempt", number=n, purchase_intent=intent, key=key)
        try:
            status, received = http_request(
                proxy_port, "POST", "/orders", {"purchase_intent": intent}, {"Idempotency-Key": key}
            )
        except (
            http.client.RemoteDisconnected,
            ConnectionResetError,
            TimeoutError,
            BrokenPipeError,
        ) as err:
            events.log("client", "transport_error", number=n, error=type(err).__name__)
            continue
        events.log("client", "response_received", number=n, status=status)
        if 200 <= status < 300:
            return True
        break
    return False


def run_case(
    name, backend_port, build, enabled, fault_path="/orders", inspect=True, expected=1, dedup=True
):
    started = now()
    e = Events()
    p = Fault(enabled, fault_path)
    reset_status, _ = http_request(backend_port, "POST", "/test/reset", {})
    if reset_status != 200:
        raise RuntimeError("reset failed")
    e.log("runner", "reset_acknowledged", status=reset_status)
    if inspect:
        code, response = http_request(backend_port, "GET", "/test/orders")
        if code != 200 or json.loads(response)["orders"]:
            raise RuntimeError("nonempty backend before case")
        e.log("backend_check", "initial_order_count", observed=0)
    intent = str(uuid.uuid4())
    with server(proxy_handler(backend_port, p, e)) as proxy_port:
        acknowledged = client(proxy_port, build, intent, e)
    orders = None
    if inspect:
        code, data = http_request(backend_port, "GET", "/test/orders")
        if code == 200:
            orders = json.loads(data)["orders"]
            e.log("backend_check", "order_count", observed=len(orders))
    client_attempts = [
        event for event in e.events if event["source"] == "client" and event["kind"] == "attempt"
    ]
    proxy_attempts = [
        event for event in e.events if event["source"] == "proxy" and event["kind"] == "request"
    ]
    errors = [event for event in e.events if event["kind"] == "transport_error"]
    received = [event for event in e.events if event["kind"] == "response_received"]
    attributed = len(client_attempts) == len(proxy_attempts) and [
        x["key"] for x in client_attempts
    ] == [x["key"] for x in proxy_attempts]
    fault_proven = (
        (
            p.fired
            and len(errors) == 1
            and errors[0]["number"] == 1
            and len(received) == 1
            and received[0]["number"] == 2
        )
        if enabled
        else not p.fired
    )
    if orders is None or not attributed or not fault_proven or not acknowledged:
        status = "INCONCLUSIVE"
    elif len(orders) == expected:
        status = "PASSED"
    else:
        status = "FAILED"
    return {
        "schema_version": VERSION,
        "kind": "actual_localhost_transport_experiment",
        "case": name,
        "started_at": started,
        "config": {
            "build": build,
            "fault": {
                "match": {"method": "POST", "path": fault_path},
                "phase": "after_2xx",
                "action": "withhold_response" if enabled else "none",
                "count": 1 if enabled else 0,
            },
            "assertion": {
                "source": "backend",
                "metric": "orders",
                "operator": "eq",
                "expected": expected,
            },
            "backend_inspection": inspect,
            "server_deduplication": dedup,
        },
        "status": status,
        "fault_fired": p.fired,
        "fault_proven": fault_proven,
        "attempts": len(client_attempts),
        "proxy_attempts": len(proxy_attempts),
        "retry_attributed": attributed,
        "client_acknowledged": acknowledged,
        "observed": len(orders) if orders is not None else None,
        "orders": orders,
        "events": e.events,
    }


def test_report(output):
    cases = []
    with tempfile.TemporaryDirectory(prefix="synclab-") as folder:
        db = pathlib.Path(folder) / "orders.sqlite"
        init_db(db)
        with server(backend_handler(db, True)) as backend:
            for name, config, count in [
                ("A1 baseline", dict(build="buggy", enabled=False), 10),
                ("A2 lost response", dict(build="buggy", enabled=True), 20),
                ("A3 fixed", dict(build="fixed", enabled=True), 20),
                ("A4 unmatched fault", dict(build="buggy", enabled=True, fault_path="/typo"), 1),
                ("A5 without backend", dict(build="buggy", enabled=True, inspect=False), 1),
            ]:
                for i in range(count):
                    cases.append(run_case(f"{name} #{i + 1}", backend, **config))
            # Prove the next execution starts with an empty database, using the same backend.
            cases.append(run_case("A8 buggy before reset", backend, "buggy", True))
            cases.append(run_case("A8 fixed after reset", backend, "fixed", True))
        with server(backend_handler(db, False)) as backend:
            cases.append(run_case("A7 deduplication disabled", backend, "fixed", True, dedup=False))

    def one(name):
        return [c for c in cases if c["case"].startswith(name)]

    def check_group(name, required_count, status, counts, attempts, same_key=None):
        values = one(name)
        assert len(values) == required_count, name
        for c in values:
            assert (c["status"], c["observed"], c["attempts"]) == (status, counts, attempts), c
            assert c["fault_proven"] and c["retry_attributed"] and c["client_acknowledged"], c
            if same_key is not None:
                attempts_list = [e["key"] for e in c["events"] if e["kind"] == "attempt"]
                assert (len(set(attempts_list)) == 1) == same_key, c
            assert len({o["purchase_intent"] for o in c["orders"]}) == 1, c

    check_group("A1", 10, "PASSED", 1, 1)
    check_group("A2", 20, "FAILED", 2, 2, False)
    check_group("A3", 20, "PASSED", 1, 2, True)
    check_group("A7", 1, "FAILED", 2, 2, True)
    check_group("A8 buggy", 1, "FAILED", 2, 2, False)
    check_group("A8 fixed", 1, "PASSED", 1, 2, True)
    assert one("A4")[0]["status"] == "INCONCLUSIVE" and not one("A4")[0]["fault_fired"]
    masked = one("A5")[0]
    assert (
        masked["status"] == "INCONCLUSIVE"
        and masked["observed"] is None
        and masked["orders"] is None
    )
    assert not any(x["source"] == "backend_check" for x in masked["events"])
    assert all(c["retry_attributed"] for c in cases)
    assert all(
        any(x["kind"] == "initial_order_count" and x["observed"] == 0 for x in c["events"])
        for c in cases
        if c["config"]["backend_inspection"]
    )
    report = {
        "schema_version": VERSION,
        "created_at": now(),
        "scope": "Real TCP/HTTP and SQLite; Python client substitute, not Android or Maestro; loopback only, no third-party traffic.",
        "all_acceptance_checks_passed": True,
        "test_cases": cases,
    }
    pathlib.Path(output).write_text(json.dumps(report, indent=2) + "\n")
    print("A1 baseline: 10/10 one order, one attempt")
    print("A2 regression: 20/20 duplicate order, two attempts, different keys, lost first response")
    print("A3 fixed: 20/20 one order, two attempts, same key")
    print("A4 unmatched fault and A5 missing evidence: INCONCLUSIVE")
    print("A6 attempts: correlated client and proxy across all cases")
    print("A7 disabled server dedup: FAILED as expected")
    print("A8 same backend reset: verified zero orders before each checked run")
    print(
        f"Completed {len(cases)} measured localhost runs; acceptance assertions passed. Android gate remains untested."
    )
    print(f"Report: {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default="result.json",
        help="write versioned evidence report (synthetic orders only)",
    )
    test_report(parser.parse_args().out)
