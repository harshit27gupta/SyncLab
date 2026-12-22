import hashlib
import json
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from actions_evidence import APK_SHA, publish, summary, validate


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


PNG = (
    b"\x89PNG\r\n\x1a\n"
    + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
    + chunk(b"IEND", b"")
)


class EvidenceTests(unittest.TestCase):
    def fixture(self, root):
        rows = []
        for index in range(1, 11):
            for mode in ("clean", "fault"):
                folder = root / f"{index:02d}-{mode}"
                folder.mkdir()
                report = {
                    "repeat_index": index,
                    "mode": mode,
                    "single_ui_post": True,
                    "note": f"SyncLab-{mode}-0123456789abcdef",
                    "verdict": "PASS" if mode == "clean" else "ASSERTION_FAILED",
                    "actual_persisted": 1 if mode == "clean" else 2,
                    "ui_observations": {"note_text_visible": True},
                    "evidence": f"{mode}-after.png",
                    "evidence_sha256": hashlib.sha256(PNG).hexdigest(),
                }
                (folder / "report.json").write_text(json.dumps(report))
                (folder / report["evidence"]).write_bytes(PNG)
                rows.append({**report, "report_path": f"{folder.name}/report.json"})
        report = {
            "status": "COMPLETE",
            "app": "Moe Memos 2.2.0",
            "server": "Memos 26.11.3",
            "apk_sha256": APK_SHA,
            "coverage": {"ui_trials": 20},
            "trials": rows,
        }
        (root / "report.json").write_text(json.dumps(report))
        return report

    def test_publication_copies_exact_files_and_summary_flags_bugs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "artifact"
            root.mkdir()
            report = self.fixture(root)
            self.assertEqual(len(validate(root)), 41)
            dest = Path(folder) / "public"
            publish(root, dest)
            self.assertEqual((dest / "10-fault/fault-after.png").read_bytes(), PNG)
            md = summary(report)
            self.assertIn("| Clean | 10 | 10 | 0 | 0 |", md)
            self.assertIn("| Fault | 10 | 0 | 10 | 0 |", md)
            self.assertIn("10 assertion failure(s)", md)
            self.assertIn("A green workflow tick", md)

    def test_rejects_incomplete_and_secret_reports_and_extra_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report = self.fixture(root)
            report["status"] = "INCONCLUSIVE"
            (root / "report.json").write_text(json.dumps(report))
            with self.assertRaises(ValueError):
                validate(root)
            report["status"] = "COMPLETE"
            (root / "report.json").write_text(json.dumps(report))
            (root / "extra.txt").write_text("do not publish")
            with self.assertRaises(ValueError):
                validate(root)
            (root / "extra.txt").unlink()
            (root / "01-clean/report.json").write_text('{"token":"memos_pat_' + "A" * 32 + '"}')
            with self.assertRaises(ValueError):
                validate(root)

    def test_measured_action_provenance_required_for_new_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report = self.fixture(root)
            report["schema_version"] = "1.4"
            commit = "a" * 40
            report["runner"] = {"commit": commit}
            for row in report["trials"]:
                row.update(
                    source_commit=commit,
                    ui_actions=[{"action": "tap", "label": "Post", "elapsed_ms": 1}],
                    ui_post_taps=1,
                )
                row["ui_observations"]["app_foreground"] = True
                (root / row["report_path"]).write_text(
                    json.dumps({k: v for k, v in row.items() if k != "report_path"})
                )
            (root / "report.json").write_text(json.dumps(report))
            self.assertEqual(len(validate(root)), 41)
            row = report["trials"][0]
            row["ui_actions"].append({"action": "tap", "label": "Post", "elapsed_ms": 2})
            (root / row["report_path"]).write_text(
                json.dumps({k: v for k, v in row.items() if k != "report_path"})
            )
            (root / "report.json").write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "Measured UI"):
                validate(root)
