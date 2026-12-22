"""Local-only HTTP fault injection. No external hosts, payloads or credentials in traces."""

import argparse
import hashlib
import http.client
import http.server
import json
import socket
import threading
import time
from urllib.parse import urlsplit

MAX_BYTES = 16 * 1024 * 1024
HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}
MUTATIONS = {"POST", "PUT", "PATCH", "DELETE"}


class Trace:
    def __init__(self, method=None, path=None, occurrence=1):
        if method and (method not in MUTATIONS or not path or not path.startswith("/")):
            raise ValueError("Fault must identify a local state-changing route")
        if occurrence < 1:
            raise ValueError("Occurrence must be positive")
        self.target = (method, path)
        self.occurrence = occurrence
        self.successes = 0
        self.fired = False
        self.events = []
        self.lock = threading.Lock()
        self.start = time.monotonic_ns()

    def completed(self, method, path, status, fingerprint):
        with self.lock:
            if (method, path) == self.target and 200 <= status < 300:
                self.successes += 1
            drop = (
                (method, path) == self.target
                and 200 <= status < 300
                and not self.fired
                and self.successes == self.occurrence
            )
            self.fired |= drop
            self.events.append(
                {
                    "seq": len(self.events) + 1,
                    "elapsed_ms": round((time.monotonic_ns() - self.start) / 1e6, 3),
                    "method": method,
                    "path": path,
                    "upstream_status": status,
                    "request_sha256": fingerprint,
                    "action": "withheld_2xx" if drop else "forwarded",
                }
            )
            return drop


def header_pairs(headers):
    blocked = HOP | {
        part.strip().lower()
        for value in headers.get_all("Connection", [])
        for part in value.split(",")
    }
    return [(k, v) for k, v in headers.items() if k.lower() not in blocked]


def make_proxy(upstream_port, trace, port=0):
    class Proxy(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def forward(self):
            self.close_connection = True
            target = urlsplit(self.path)
            if (
                not self.path.startswith("/")
                or self.path.startswith("//")
                or target.netloc
                or target.scheme
                or target.fragment
            ):
                self.send_error(400, "Only local origin-form requests accepted")
                return
            if self.headers.get("Transfer-Encoding"):
                self.send_error(501, "Chunked request unsupported")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > MAX_BYTES:
                    raise ValueError()
                body = self.rfile.read(length) if length else b""
                if len(body) != length:
                    raise ValueError()
            except ValueError:
                self.send_error(400, "Invalid body length")
                return
            conn = http.client.HTTPConnection("127.0.0.1", upstream_port, timeout=20)
            try:
                conn.putrequest(self.command, self.path, skip_accept_encoding=True)
                for k, v in header_pairs(self.headers):
                    conn.putheader(k, v)
                conn.putheader("Content-Length", str(length))
                conn.endheaders(body)
                response = conn.getresponse()
                payload = response.read(MAX_BYTES + 1)
                if len(payload) > MAX_BYTES:
                    raise ValueError("response too large")
                drop = trace.completed(
                    self.command, target.path, response.status, hashlib.sha256(body).hexdigest()
                )
                if drop:
                    # Upstream response has already been fully read, and no bytes have
                    # been written to the downstream socket.
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return
                self.send_response_only(response.status, response.reason)
                for k, v in header_pairs(response.headers):
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Connection", "close")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(payload)
            except (OSError, http.client.HTTPException, ValueError):
                try:
                    self.send_error(502, "Loopback upstream unavailable")
                except OSError:
                    pass
            finally:
                conn.close()

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = forward

    return http.server.ThreadingHTTPServer(("127.0.0.1", port), Proxy)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--upstream-port", type=int, required=True)
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--method", choices=sorted(MUTATIONS))
    p.add_argument("--path")
    p.add_argument("--occurrence", type=int, default=1)
    p.add_argument("--trace", required=True)
    a = p.parse_args()
    trace = Trace(a.method, a.path, a.occurrence)
    server = make_proxy(a.upstream_port, trace, a.port)
    print(f"Listening at http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        with open(a.trace, "w") as out:
            json.dump({"fired": trace.fired, "events": trace.events}, out, indent=2)
