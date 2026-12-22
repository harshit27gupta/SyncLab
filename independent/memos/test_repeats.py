import json
import tempfile
import unittest
from pathlib import Path

from repeats import persist_trial, schedule, summarize


class RepeatTests(unittest.TestCase):
    def test_twenty_trial_schedule(self):
        jobs = schedule(10)
        self.assertEqual(len(jobs), 20)
        self.assertEqual(jobs[:2], [(1, "clean"), (1, "fault")])
        self.assertEqual(jobs[-2:], [(10, "clean"), (10, "fault")])
        self.assertEqual(schedule(10, ("fault",)), [(i, "fault") for i in range(1, 11)])
        with self.assertRaises(ValueError):
            schedule(0)

    def test_every_report_written_separately_and_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rows = [
                persist_trial(
                    root,
                    index,
                    mode,
                    {
                        "verdict": "PASS" if mode == "clean" else "ASSERTION_FAILED",
                        "actual_persisted": 1 if mode == "clean" else 2,
                    },
                )
                for index, mode in schedule(10)
            ]
            self.assertEqual(len(list(root.glob("*/report.json"))), 20)
            self.assertEqual(
                json.loads((root / "10-fault/report.json").read_text())["actual_persisted"], 2
            )
            summary = summarize(rows, 10)
            self.assertEqual(summary["clean"]["pass"], 10)
            self.assertEqual(summary["fault"]["assertion_failed"], 10)
