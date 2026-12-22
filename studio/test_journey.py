import tempfile
import unittest
from pathlib import Path

from journey import MAX_STEPS, Recorder, candidates, load


class JourneyTests(unittest.TestCase):
    def test_mutation_occurrences(self):
        rows = [
            {"method": "GET", "path": "/orders", "upstream_status": 200},
            {"method": "POST", "path": "/orders", "upstream_status": 500},
            {"method": "POST", "path": "/orders", "upstream_status": 200},
            {"method": "POST", "path": "/orders", "upstream_status": 201},
            {"method": "PUT", "path": "/cart", "upstream_status": 204},
        ]
        self.assertEqual(
            candidates(rows),
            [
                {"method": "POST", "path": "/orders", "occurrence": 1},
                {"method": "POST", "path": "/orders", "occurrence": 2},
                {"method": "PUT", "path": "/cart", "occurrence": 1},
            ],
        )

    def test_record_scope_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            r = Recorder(
                {
                    "package": "com.example.app",
                    "sha256": "test",
                    "activity": "com.example.app/.Main",
                },
                1,
            )
            r.add("tap", {"x": 123, "y": 456})
            records = [
                {"method": "POST", "path": "/excluded", "upstream_status": 200},
                {"method": "POST", "path": "/orders", "upstream_status": 200},
            ]
            entry = r.save(folder, records)
            self.assertEqual(load(folder, entry["id"]), entry)
            self.assertEqual(entry["candidates"][0]["path"], "/orders")
            self.assertRaises(ValueError, load, folder, "../secret")

    def test_bounded(self):
        r = Recorder({}, 0)
        for _ in range(MAX_STEPS):
            r.add("back", {})
        self.assertRaises(RuntimeError, r.add, "tap", {"x": 1, "y": 2})


if __name__ == "__main__":
    unittest.main()
