import tempfile
import threading
import unittest
from pathlib import Path

from session_queue import SessionQueue


class SessionQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "queue.sqlite"
        self.queue = SessionQueue(self.path)

    def test_fifo_and_exclusive_claim(self):
        first = self.queue.enqueue("a")
        second = self.queue.enqueue("b")
        self.assertEqual(self.queue.claim(), {"id": first, "apk": "a"})
        self.assertIsNone(self.queue.claim())
        self.queue.transition(first, "starting", "ready")
        self.assertIsNone(self.queue.claim())
        self.queue.transition(first, "ready", "stopping")
        self.queue.transition(first, "stopping", "complete")
        self.assertEqual(self.queue.claim()["id"], second)

    def test_restart_marks_interrupted_session_failed_and_preserves_fifo(self):
        first = self.queue.enqueue("a")
        second = self.queue.enqueue("b")
        self.queue.claim()
        restarted = SessionQueue(self.path)
        self.assertEqual(restarted.claim()["id"], second)
        self.assertEqual(
            next(job for job in restarted.recent() if job["id"] == first)["state"], "failed"
        )

    def test_concurrent_claims_one_winner(self):
        expected = self.queue.enqueue("a")
        self.queue.enqueue("b")
        results = []
        threads = [
            threading.Thread(target=lambda: results.append(self.queue.claim())) for _ in range(5)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual([job["id"] for job in results if job], [expected])

    def test_cancel_and_queue_capacity(self):
        first = self.queue.enqueue("a")
        self.queue.cancel(first)
        for _ in range(10):
            self.queue.enqueue("b")
        with self.assertRaises(ValueError):
            self.queue.enqueue("c")
        self.assertNotEqual(self.queue.claim()["id"], first)
        with self.assertRaises(RuntimeError):
            self.queue.cancel(first)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        from session_queue import SessionWorker

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.queue = SessionQueue(Path(self.temp.name) / "queue.sqlite")

        class FakeDevice:
            def __init__(self):
                self.lock = threading.RLock()
                self.busy = False
                self.device = None
                self.running = False
                self.installed = None
                self.message = ""

            def task(self, name, callback):
                self.busy = True
                try:
                    callback()
                except RuntimeError as error:
                    self.message = str(error)
                finally:
                    self.busy = False

            def start_device(self):
                self.running = True

            def install(self, apk):
                if apk == "invalid":
                    raise RuntimeError("bad package")
                self.installed = apk

            def owns(self):
                return self.running

            def stop(self):
                self.running = False

        self.device = FakeDevice()
        self.worker = SessionWorker(self.device, self.queue)

    def test_install_and_release_then_start_next(self):
        first = self.queue.enqueue("one")
        self.queue.enqueue("two")
        self.worker.tick()
        self.assertEqual(self.queue.active()["id"], first)
        self.assertEqual(self.device.installed, "one")
        self.assertTrue(self.queue.references("one"))
        self.worker.tick()
        self.assertEqual(self.device.installed, "one")
        self.worker.end()
        self.assertFalse(self.device.running)
        self.assertFalse(self.queue.references("one"))
        self.worker.tick()
        self.assertEqual(self.device.installed, "two")

    def test_install_failure_stops_device_and_next_job_can_start(self):
        failed = self.queue.enqueue("invalid")
        next_job = self.queue.enqueue("working")
        self.worker.tick()
        self.assertFalse(self.device.running)
        self.assertEqual(
            next(job for job in self.queue.recent() if job["id"] == failed)["state"], "failed"
        )
        self.worker.tick()
        self.assertEqual(self.queue.active()["id"], next_job)
