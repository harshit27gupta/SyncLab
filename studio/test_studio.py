import http.server
import json
import threading
import unittest

from server import Studio, Trace


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        data = json.dumps({"data": {"orders": [{"ref": "a"}, {"ref": "a"}, {"ref": "b"}]}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class StudioTests(unittest.TestCase):
    def test_nested_filtered_oracle(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            cfg = {
                "port": server.server_port,
                "path": "/orders",
                "list_key": "data.orders",
                "field": "ref",
                "value": "a",
            }
            self.assertEqual(Studio().read_oracle(cfg), 2)
            cfg["value"] = "missing"
            self.assertEqual(Studio().read_oracle(cfg), 0)
            cfg["field"] = ""
            self.assertEqual(Studio().read_oracle(cfg), 3)
            cfg["list_key"] = ""
            self.assertRaises(ValueError, Studio().read_oracle, cfg)
        finally:
            server.shutdown()
            server.server_close()

    def test_foreground_is_measured_from_resumed_activity(self):
        from unittest.mock import Mock

        studio = Studio()
        studio.active_app = {"package": "me.mudkip.moememos"}
        studio.check = Mock()
        studio.owns = Mock(return_value=True)
        studio.adb = Mock()
        studio.adb.return_value.stdout = "topResumedActivity: me.mudkip.moememos/.MainActivity"
        self.assertIs(studio.foreground(), True)
        studio.adb.return_value.stdout = "topResumedActivity: other.app/.Activity"
        with self.assertRaises(RuntimeError):
            studio.foreground()

    def test_one_shot_fault(self):
        t = Trace("POST", "/orders", 1)
        self.assertFalse(t.completed("GET", "/orders", 200, "a"))
        self.assertFalse(t.completed("POST", "/orders", 500, "a"))
        self.assertTrue(t.completed("POST", "/orders", 200, "a"))
        self.assertFalse(t.completed("POST", "/orders", 200, "a"))
        self.assertTrue(t.fired)


if __name__ == "__main__":
    unittest.main()
