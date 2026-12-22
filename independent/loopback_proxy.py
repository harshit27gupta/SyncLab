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
        self.connection_count = 0
        self.unresolved_requests = 0

    def unresolved(self):
        with self.lock:
            self.unresolved_requests += 1

    def next_connection(self):
        with self.lock:
            self.connection_count += 1
            return self.connection_count

    def completed(self, method, path, status, fingerprint, connection=None):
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
                    **(connection or {}),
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


class LocalProxyServer(http.server.ThreadingHTTPServer):
    """Retire active client sockets when the trial ends, including idle keep-alive sockets."""

    def __init__(self, address, handler):
        self.clients = set()
        self.clients_lock = threading.Lock()
        self.inflight = 0
        self.draining = False
        self.drain_condition = threading.Condition()
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        with self.clients_lock:
            self.clients.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        with self.clients_lock:
            self.clients.discard(request)
        super().shutdown_request(request)

    def begin_request(self):
        with self.drain_condition:
            if self.draining:
                return False
            self.inflight += 1
            return True

    def end_request(self):
        with self.drain_condition:
            self.inflight -= 1
            self.drain_condition.notify_all()

    def drain(self, timeout=35):
        """Refuse new forwarding, stop accepting sockets, and wait for in-flight requests."""
        with self.drain_condition:
            self.draining = True
            self.drain_condition.notify_all()
        self.shutdown()
        with self.drain_condition:
            return self.drain_condition.wait_for(lambda: self.inflight == 0, timeout=timeout)

    def server_close(self):
        with self.clients_lock:
            for client in self.clients:
                try:
                    client.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        super().server_close()


def make_proxy(upstream_port, trace, port=0, keep_alive=False):
    class Proxy(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            super().setup()
            self.connection_id = trace.next_connection()
            self.request_index = 0
            self.upstream = None
            self.connection.settimeout(30)

        def finish(self):
            try:
                super().finish()
            finally:
                if self.upstream:
                    self.upstream.close()

        def log_message(self, *args):
            pass

        def forward(self):
            if not self.server.begin_request():
                self.close_connection = True
                return
            try:
                self.forward_request()
            finally:
                self.server.end_request()

        def forward_request(self):
            self.close_connection = self.close_connection or not keep_alive
            self.request_index += 1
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
            conn = self.upstream
            if conn is None:
                conn = http.client.HTTPConnection("127.0.0.1", upstream_port, timeout=20)
                if keep_alive:
                    self.upstream = conn
            reused_upstream = conn.sock is not None
            recorded = False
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
                    self.command,
                    target.path,
                    response.status,
                    hashlib.sha256(body).hexdigest(),
                    {
                        "downstream_connection_id": self.connection_id,
                        "downstream_request_index": self.request_index,
                        "upstream_connection_reused": reused_upstream,
                    }
                    if keep_alive
                    else None,
                )
                recorded = True
                if drop:
                    self.close_connection = True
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
                self.send_header("Connection", "close" if self.close_connection else "keep-alive")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(payload)
            except (OSError, http.client.HTTPException, ValueError):
                if not recorded:
                    trace.unresolved()
                self.close_connection = True
                try:
                    self.send_error(502, "Loopback upstream unavailable")
                except OSError:
                    pass
            finally:
                if self.close_connection or not keep_alive:
                    conn.close()

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = forward

    return LocalProxyServer(("127.0.0.1", port), Proxy)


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
