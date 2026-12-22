"""Evidence rules for the independent Memos report."""

import unittest

from android_trial import evaluate_trial


class ReportVerdictTests(unittest.TestCase):
    def setUp(self):
        self.mutation = {"method": "POST", "path": "/api/memos", "upstream_status": 200}
        self.events = [self.mutation]

    def test_clean_and_fault_pass_only_with_verified_ui_and_state(self):
        self.assertEqual(evaluate_trial("clean", False, self.events, 1, True)[0], "PASS")
        self.assertEqual(evaluate_trial("fault", True, self.events, 1, True)[0], "PASS")

    def test_duplicate_is_backend_assertion_failure(self):
        self.assertEqual(evaluate_trial("fault", True, self.events, 2, True)[0], "ASSERTION_FAILED")

    def test_no_success_fault_or_ui_evidence_is_inconclusive(self):
        self.assertEqual(evaluate_trial("fault", False, self.events, 1, True)[0], "INCONCLUSIVE")
        self.assertEqual(evaluate_trial("clean", False, [], 0, True)[0], "INCONCLUSIVE")
        self.assertEqual(evaluate_trial("clean", False, self.events, 1, False)[0], "INCONCLUSIVE")
