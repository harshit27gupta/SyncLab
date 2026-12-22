import http.client
import http.server
import json
import threading
import unittest

from loopback_proxy import Trace, make_proxy


class Backend(http.server.BaseHTTPRequestHandler):
    amount = 0

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("GROCY-API-KEY") != "synthetic-only":
            self.send_error(403)
            return
        if self.path.startswith("/api/objects/shopping_list"):
            Backend.amount += body["amount"]
            self.reply(201, {"amount": Backend.amount})
        else:
            self.reply(404, {})

    def do_GET(self):
        self.reply(200, {"amount": Backend.amount})

    def reply(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class TestProxy(unittest.TestCase):
    def setUp(self):
        Backend.amount = 0
        self.backend = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Backend)
        self.trace = Trace("POST", "/api/objects/shopping_list")
        self.proxy = make_proxy(self.backend.server_port, self.trace)
        for server in (self.backend, self.proxy):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

    def request(self, method, path, body=None, key="synthetic-only", direct=False):
        port = self.backend.server_port if direct else self.proxy.server_port
        from contextlib import closing

        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as c:
            c.request(method, path, body, {"GROCY-API-KEY": key})
            r = c.getresponse()
            return r.status, r.read()

    def test_lost_response_then_retry(self):
        path = "/api/objects/shopping_list?test=private"
        with self.assertRaises(http.client.RemoteDisconnected):
            self.request("POST", path, '{"amount":1}')
        self.assertEqual(self.request("GET", "/", direct=True)[1], b'{"amount": 1}')
        self.assertEqual(self.request("POST", path, '{"amount":1}')[0], 201)
        self.assertEqual(self.request("GET", "/", direct=True)[1], b'{"amount": 2}')
        self.assertEqual([e["action"] for e in self.trace.events], ["withheld_2xx", "forwarded"])
        self.assertNotIn("private", json.dumps(self.trace.events))
        self.assertNotIn("synthetic-only", json.dumps(self.trace.events))

    def test_non_2xx_does_not_consume_fault(self):
        self.assertEqual(
            self.request("POST", "/api/objects/shopping_list", '{"amount":1}', key="wrong")[0], 403
        )
        self.assertFalse(self.trace.fired)
        self.assertEqual(Backend.amount, 0)

    def test_keep_alive_reuses_connections_and_drops_only_fault_socket(self):
        # Backend deliberately permits persistent HTTP/1.1 connections.
        Backend.protocol_version = "HTTP/1.1"
        self.addCleanup(setattr, Backend, "protocol_version", "HTTP/1.0")
        self.trace = Trace("POST", "/api/objects/shopping_list")
        proxy = make_proxy(self.backend.server_port, self.trace, keep_alive=True)
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        self.addCleanup(proxy.server_close)
        self.addCleanup(proxy.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", proxy.server_port, timeout=5)
        self.addCleanup(conn.close)
        for _ in range(2):
            conn.request("GET", "/")
            response = conn.getresponse()
            self.assertEqual(response.getheader("Connection"), "keep-alive")
            response.read()
        conn.request(
            "POST",
            "/api/objects/shopping_list",
            '{"amount":1}',
            {"GROCY-API-KEY": "synthetic-only"},
        )
        with self.assertRaises(http.client.RemoteDisconnected):
            conn.getresponse()
        conn.request(
            "POST",
            "/api/objects/shopping_list",
            '{"amount":1}',
            {"GROCY-API-KEY": "synthetic-only"},
        )
        self.assertEqual(conn.getresponse().read(), b'{"amount": 2}')
        first, second, fault, retry = self.trace.events
        self.assertEqual(first["downstream_connection_id"], second["downstream_connection_id"])
        self.assertEqual(fault["downstream_request_index"], 3)
        self.assertTrue(fault["upstream_connection_reused"])
        self.assertNotEqual(fault["downstream_connection_id"], retry["downstream_connection_id"])
        self.assertEqual(fault["action"], "withheld_2xx")
        self.assertEqual(retry["action"], "forwarded")

    def test_drain_waits_for_admitted_post_and_refuses_new_requests(self):
        from unittest.mock import patch

        entered, release, drained = threading.Event(), threading.Event(), threading.Event()
        original = Backend.do_POST

        def slow(handler):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test timed out")
            original(handler)

        result = []
        path = "/api/objects/shopping_list"

        def request():
            try:
                self.request("POST", path, '{"amount":1}')
            except http.client.RemoteDisconnected:
                pass

        def drain():
            result.append(self.proxy.drain(timeout=5))
            drained.set()

        with patch.object(Backend, "do_POST", slow):
            thread = threading.Thread(target=request, daemon=True)
            thread.start()
            self.assertTrue(entered.wait(2))
            draining = threading.Thread(target=drain, daemon=True)
            draining.start()
            try:
                with self.proxy.drain_condition:
                    self.assertTrue(
                        self.proxy.drain_condition.wait_for(lambda: self.proxy.draining, timeout=2)
                    )
                self.assertFalse(self.proxy.begin_request())
                self.assertFalse(drained.is_set())
                self.assertEqual(Backend.amount, 0)
            finally:
                release.set()
            self.assertTrue(drained.wait(5))
            thread.join(5)
            draining.join(5)
        self.assertEqual(result, [True])
        self.assertEqual(Backend.amount, 1)
        self.assertEqual(len(self.trace.events), 1)

    def test_absolute_uri_rejected(self):
        self.assertEqual(self.request("GET", "http://example.com/")[0], 400)
        self.assertFalse(self.trace.events)


if __name__ == "__main__":
    unittest.main()
