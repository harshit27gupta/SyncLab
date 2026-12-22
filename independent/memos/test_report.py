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


class ForegroundLossTests(unittest.TestCase):
    def test_foreground_loss_preserves_trace_state_and_screenshot(self):
        import tempfile
        import threading
        import time
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from android_trial import trial

        for count, verdict in ((1, "INCONCLUSIVE"), (2, "ASSERTION_FAILED")):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as folder:
                studio = Mock()
                studio.foreground.side_effect = [
                    True,
                    RuntimeError("not foreground"),
                    RuntimeError("not foreground"),
                ]
                events = [
                    {
                        "method": "POST",
                        "path": "/api/memos",
                        "upstream_status": 200,
                        "action": "withheld_2xx",
                    }
                ]
                studio.trace = SimpleNamespace(
                    lock=threading.Lock(),
                    events=events,
                    fired=True,
                    start=time.monotonic_ns(),
                    unresolved_requests=0,
                )
                studio.screen.return_value = b"original screenshot"
                ui = Mock()
                ui.edits.return_value = [Mock()]
                ui.post_taps = 1
                ui.actions = [{"action": "tap", "label": "Post"}]
                ids = [f"memos/{i}" for i in range(count)]
                with (
                    patch("android_trial.matching", side_effect=[[], ids, ids]),
                    patch("android_trial.time.sleep"),
                ):
                    result = trial(
                        studio, ui, 5230, "synthetic", "fault", Path(folder), observe_seconds=2
                    )
                self.assertFalse(result["ui_observations"]["app_foreground"])
                self.assertEqual(result["events"], events)
                self.assertEqual(result["timeline"][-1]["distinct_record_ids"], ids)
                self.assertEqual(result["verdict"], verdict)
                self.assertEqual(
                    (Path(folder) / result["evidence"]).read_bytes(), b"original screenshot"
                )
                self.assertTrue(result["errors"])
                studio.stop_proxy.assert_called_once()

    def test_screenshot_failure_retains_backend_and_trace(self):
        import tempfile
        import threading
        import time
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from android_trial import trial

        with tempfile.TemporaryDirectory() as folder:
            studio = Mock()
            studio.foreground.side_effect = [True, RuntimeError("gone"), RuntimeError("gone")]
            studio.trace = SimpleNamespace(
                lock=threading.Lock(),
                events=[{"method": "POST", "path": "/api/memos", "upstream_status": 200}],
                fired=True,
                start=time.monotonic_ns(),
                unresolved_requests=0,
            )
            studio.screen.side_effect = RuntimeError("emulator unavailable")
            ui = Mock()
            ui.edits.return_value = [Mock()]
            ui.post_taps = 1
            ui.actions = [{"action": "tap", "label": "Post"}]
            with (
                patch(
                    "android_trial.matching",
                    side_effect=[[], ["memos/a", "memos/b"], ["memos/a", "memos/b"]],
                ),
                patch("android_trial.time.sleep"),
            ):
                result = trial(
                    studio, ui, 5230, "synthetic", "fault", Path(folder), observe_seconds=2
                )
            self.assertEqual(result["verdict"], "ASSERTION_FAILED")
            self.assertIsNone(result["evidence"])
            self.assertEqual(result["actual_persisted"], 2)
            self.assertTrue(result["events"])
            self.assertTrue(any(e["stage"] == "screenshot" for e in result["errors"]))


class FinalSampleTests(unittest.TestCase):
    def test_retry_during_ui_check_and_drain_cannot_give_false_pass(self):
        import tempfile
        import threading
        import time
        import xml.etree.ElementTree as ET
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from android_trial import trial

        with tempfile.TemporaryDirectory() as folder:
            studio = Mock()
            studio.foreground.return_value = True
            studio.trace = SimpleNamespace(
                lock=threading.Lock(),
                events=[
                    {
                        "method": "POST",
                        "path": "/api/memos",
                        "upstream_status": 200,
                        "action": "withheld_2xx",
                    }
                ],
                fired=True,
                start=time.monotonic_ns(),
                unresolved_requests=0,
            )
            studio.screen.return_value = b"original screenshot"
            ui = Mock()
            ui.edits.return_value = [Mock()]
            ui.post_taps = 1
            ui.actions = [{"action": "tap", "label": "Post"}]
            state = []

            def sample(_port, _access, marker):
                if not state:
                    state.append("baseline")
                    ui.hierarchy.return_value = [ET.Element("node", text=marker)]
                    return []
                if state[-1] == "drained":
                    return ["memos/first", "memos/retry"]
                return ["memos/first"]

            def drain(**kwargs):
                self.assertEqual(kwargs, {"drain": True})
                state.append("drained")
                studio.trace.events.append(
                    {
                        "method": "POST",
                        "path": "/api/memos",
                        "upstream_status": 200,
                        "action": "forwarded",
                    }
                )

            studio.stop_proxy.side_effect = drain
            with (
                patch("android_trial.matching", side_effect=sample),
                patch("android_trial.time.sleep"),
            ):
                result = trial(
                    studio, ui, 5230, "synthetic", "fault", Path(folder), observe_seconds=2
                )
            self.assertEqual(result["timeline"][0]["persisted"], 1)
            self.assertEqual(result["timeline"][-1]["persisted"], 2)
            self.assertEqual(result["timeline"][-1]["sample_kind"], "final_after_drain")
            self.assertEqual(len(result["events"]), 2)
            self.assertEqual(result["verdict"], "ASSERTION_FAILED")

    def test_ui_timestamp_uses_proxy_trace_origin(self):
        from unittest.mock import Mock, patch

        from android_trial import UI

        ui = UI(Mock())
        ui.begin_trial(1000000000)
        with patch("android_trial.time.monotonic_ns", return_value=1005000000):
            ui.record_action("tap", "Post")
        self.assertEqual(ui.actions[0]["elapsed_ms"], 5.0)
