"""Offline engine regression tests; use the real Android report separately."""

import unittest

from android_explorer import SPEC, Target, candidates, evaluate, evidence_verdict, minimize


class ExplorerTests(unittest.TestCase):
    def test_baseline_derived_candidates_and_no_get(self):
        r = {
            "status": "PASSED",
            "target_plan": [],
            "host_events": [
                {
                    "kind": "upstream_response",
                    "method": "GET",
                    "path": "/inventory",
                    "occurrence": 1,
                    "status": 200,
                },
                {
                    "kind": "upstream_response",
                    "method": "POST",
                    "path": "/different",
                    "occurrence": 1,
                    "status": 201,
                },
                {
                    "kind": "upstream_response",
                    "method": "POST",
                    "path": "/not-succeeded",
                    "occurrence": 1,
                    "status": 500,
                },
            ],
        }
        self.assertEqual(candidates(r), (Target("POST", "/different", 1),))
        r["status"] = "INCONCLUSIVE"
        with self.assertRaises(ValueError):
            candidates(r)

    def test_reduce_unrelated_faults(self):
        a, b, c = tuple(Target("POST", f"/{x}", 1) for x in "abc")
        visited = []

        def replay(p, sig):
            visited.append(p)
            return b in p and sig == ["bug"]

        self.assertEqual(minimize((a, b, c), ["bug"], replay), (b,))
        self.assertIn((), visited)

    def test_two_fault_interaction_preserved(self):
        a, b, c = tuple(Target("POST", f"/{x}", 1) for x in "abc")
        self.assertEqual(minimize((a, b, c), ["bug"], lambda p, sig: a in p and c in p), (a, c))

    def test_unknown_backend_never_passes(self):
        self.assertTrue(all(a["status"] == "INCONCLUSIVE" for a in evaluate(SPEC, None)))
        r = evidence_verdict([], [], None, (), True, "r", SPEC)
        self.assertEqual(r["status"], "INCONCLUSIVE")
        self.assertFalse(r["evidence_complete"])

    def test_assertions(self):
        rows = [{"path": "/cart"}, {"path": "/orders"}, {"path": "/orders"}, {"path": "/receipts"}]
        self.assertEqual(
            [a["status"] for a in evaluate(SPEC, rows)], ["PASSED", "FAILED", "PASSED"]
        )
        with self.assertRaises(ValueError):
            evaluate(
                [
                    {
                        "id": "x",
                        "metric": "unknown",
                        "operator": "eq",
                        "expected": 1,
                        "path": "/cart",
                    }
                ],
                rows,
            )

    def test_wrong_key_and_unmatched_fault(self):
        req = {"kind": "request", "method": "POST", "path": "/cart", "occurrence": 1, "key": "a"}
        forwarded = {**req, "kind": "response_forwarded", "status": 201}
        device = [
            {"kind": "attempt", "path": "/cart", "number": 1, "key": "b"},
            {
                "kind": "response_received",
                "path": "/cart",
                "number": 1,
                "key": "b",
                "detail": "201",
            },
        ]
        self.assertEqual(
            evidence_verdict([req, forwarded], device, [], (), True, "r", SPEC)["status"],
            "INCONCLUSIVE",
        )
        device = [{**d, "key": "a"} for d in device]
        target = Target("POST", "/unknown", 1)
        self.assertEqual(
            evidence_verdict([req, forwarded], device, [], (target,), True, "r", SPEC)["status"],
            "INCONCLUSIVE",
        )

    def test_transport_error_must_match_withheld_response(self):
        req = {"kind": "request", "method": "POST", "path": "/cart", "occurrence": 1, "key": "a"}
        withheld = {**req, "kind": "response_withheld", "status": 201}
        device = [
            {"kind": "attempt", "path": "/cart", "number": 1, "key": "a"},
            {
                "kind": "response_received",
                "path": "/cart",
                "number": 1,
                "key": "a",
                "detail": "201",
            },
        ]
        self.assertEqual(
            evidence_verdict(
                [req, withheld], device, [], (Target("POST", "/cart", 1),), True, "r", SPEC
            )["status"],
            "INCONCLUSIVE",
        )


if __name__ == "__main__":
    unittest.main()
