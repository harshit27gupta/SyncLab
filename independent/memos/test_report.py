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


class UIActionEvidenceTests(unittest.TestCase):
    def test_actions_are_counted_only_after_successful_input(self):
        import xml.etree.ElementTree as ET
        from unittest.mock import Mock

        from android_trial import UI

        studio = Mock()
        studio.adb.return_value.returncode = 0
        ui = UI(studio)
        button = ET.fromstring(
            '<node text="Post" enabled="true" clickable="true" bounds="[0,0][20,20]"/>'
        )
        ui.wait = Mock(return_value=[button])
        ui.begin_trial()
        ui.click("Post")
        self.assertEqual(ui.post_taps, 1)
        self.assertEqual(ui.actions[0]["label"], "Post")
        studio.input_action.side_effect = RuntimeError("failed input")
        with self.assertRaises(RuntimeError):
            ui.click("Post")
        self.assertEqual(ui.post_taps, 1)
        studio.input_action.side_effect = None
        ui.click("Post")
        self.assertEqual(ui.post_taps, 2)
        ui.begin_trial()
        self.assertEqual(ui.post_taps, 0)
        ui.type_at(button, "synthetic-secret")
        self.assertEqual([event["action"] for event in ui.actions], ["tap", "type_text"])
        self.assertNotIn("synthetic-secret", str(ui.actions))
