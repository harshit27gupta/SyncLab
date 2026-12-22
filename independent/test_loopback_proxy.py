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

    def test_absolute_uri_rejected(self):
        self.assertEqual(self.request("GET", "http://example.com/")[0], 400)
        self.assertFalse(self.trace.events)


if __name__ == "__main__":
    unittest.main()
