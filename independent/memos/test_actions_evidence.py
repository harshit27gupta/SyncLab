import hashlib
import json
import shutil
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from actions_evidence import APK_SHA, publish, summary, validate
from repeats import summarize


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png_for(seed):
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes([0, seed, 0, 0])))
        + chunk(b"IEND", b"")
    )


class EvidenceTests(unittest.TestCase):
    def fixture(self, root):
        rows = []
        for index in range(1, 11):
            for mode in ("clean", "fault"):
                folder = root / f"{index:02d}-{mode}"
                folder.mkdir()
                count = 1 if mode == "clean" else 2
                png = png_for(index * 2 + (mode == "fault"))
                events = [
                    {
                        "seq": n,
                        "elapsed_ms": n * 10,
                        "method": "POST",
                        "path": "/api/memos",
                        "upstream_status": 200,
                        "request_sha256": "a" * 64,
                        "action": "withheld_2xx" if mode == "fault" and n == 1 else "forwarded",
                    }
                    for n in range(1, count + 1)
                ]
                report = {
                    "repeat_index": index,
                    "mode": mode,
                    "single_ui_post": True,
                    "note": f"SyncLab-{mode}-{index:016x}",
                    "verdict": "PASS" if mode == "clean" else "ASSERTION_FAILED",
                    "before_persisted": 0,
                    "expected_persisted": 1,
                    "actual_persisted": count,
                    "fault_fired": mode == "fault",
                    "fault_spec": {"method": "POST", "path": "/api/memos", "occurrence": 1}
                    if mode == "fault"
                    else None,
                    "events": events,
                    "timeline": [
                        {
                            "elapsed_seconds": 20.1,
                            "persisted": count,
                            "distinct_record_ids": [
                                f"memos/{index}-{mode}-{n}" for n in range(count)
                            ],
                        }
                    ],
                    "observation_seconds": 20.1,
                    "ui_observations": {"note_text_visible": True, "app_foreground": True},
                    "evidence": f"{mode}-after.png",
                    "evidence_sha256": hashlib.sha256(png).hexdigest(),
                }
                (folder / "report.json").write_text(json.dumps(report))
                (folder / report["evidence"]).write_bytes(png)
                rows.append({**report, "report_path": f"{folder.name}/report.json"})
        report = {
            "schema_version": "1.2",
            "runner": {"emulator_managed_by_synclab": True, "commit": None},
            "repeat_count_per_mode": 10,
            "observation_seconds_requested": 20,
            "status": "COMPLETE",
            "app": "Moe Memos 2.2.0",
            "server": "Memos 26.11.3",
            "apk_sha256": APK_SHA,
            "coverage": {
                "ui_trials": 20,
                "planned": 20,
                "completed": [f"{r['repeat_index']:02d}-{r['mode']}" for r in rows],
            },
            "summary": summarize(rows, 10),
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
            self.assertEqual(
                (dest / "10-fault/fault-after.png").read_bytes(),
                (root / "10-fault/fault-after.png").read_bytes(),
            )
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
            report["runner"] = {"commit": commit, "emulator_managed_by_synclab": True}
            report["modes"] = ["clean", "fault"]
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

    def mutate_published(self, mutation, expected_error):
        """Mutate only a temporary copy of actual hosted evidence, including the summary."""
        source = Path(__file__).resolve().parents[2] / "docs/evidence/memos-hosted-run-51150759130"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "copy"
            shutil.copytree(source, root)
            report = json.loads((root / "report.json").read_text())
            mutation(report)
            for row in report["trials"]:
                (root / row["report_path"]).write_text(
                    json.dumps({k: v for k, v in row.items() if k != "report_path"})
                )
            report["summary"] = summarize(report["trials"], 10)
            (root / "report.json").write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, expected_error):
                validate(root)

    def test_reject_flipped_fault_pass(self):
        self.mutate_published(
            lambda r: [t.update(verdict="PASS") for t in r["trials"] if t["mode"] == "fault"],
            "verdict disagrees",
        )

    def test_reject_all_inconclusive_labels(self):
        self.mutate_published(
            lambda r: [t.update(verdict="INCONCLUSIVE") for t in r["trials"]], "verdict disagrees"
        )

    def test_reject_genuine_inconclusive_trial_in_complete_suite(self):
        def mutate(r):
            t = r["trials"][0]
            t["ui_observations"]["note_text_visible"] = False
            t["verdict"] = "INCONCLUSIVE"

        self.mutate_published(mutate, "Inconclusive trial")

    def test_reject_fault_not_fired(self):
        self.mutate_published(
            lambda r: r["trials"][1].update(fault_fired=False), "fault not proven"
        )

    def test_reject_empty_events(self):
        self.mutate_published(lambda r: r["trials"][1].update(events=[]), "Missing events")

    def test_reject_empty_timeline(self):
        self.mutate_published(lambda r: r["trials"][1].update(timeline=[]), "Missing events")

    def test_reject_count_id_mismatch(self):
        self.mutate_published(
            lambda r: r["trials"][1]["timeline"][-1].update(distinct_record_ids=["memos/onlyOne"]),
            "server IDs/count",
        )

    def test_reject_missing_or_unknown_schema(self):
        for version in (None, "1.6", "999"):
            with self.subTest(version=version):
                self.mutate_published(
                    lambda r: r.update(schema_version=version), "Unknown or missing report schema"
                )

    def test_published_fault_only_and_paired_suites(self):
        root = Path(__file__).resolve().parents[2] / "docs/evidence"
        self.assertEqual(
            len(validate(root / "moememos-2.2.0", expected_modes=("clean", "fault"))), 41
        )
        self.assertEqual(
            len(validate(root / "moememos-2.2.0-keepalive", expected_modes=("fault",))), 21
        )
        self.assertEqual(
            len(validate(root / "memos-hosted-run-51150759130", expected_modes=("clean", "fault"))),
            41,
        )
        with self.assertRaisesRegex(ValueError, "Suite modes"):
            validate(root / "moememos-2.2.0-keepalive", expected_modes=("clean", "fault"))

    def test_workflow_run_id_and_commit_must_match(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report = self.fixture(root)
            sha = "a" * 40
            report.update(
                schema_version="1.4",
                modes=["clean", "fault"],
                runner={"commit": sha, "github_run_id": "123", "emulator_managed_by_synclab": True},
            )
            for row in report["trials"]:
                row.update(
                    source_commit=sha,
                    ui_actions=[{"action": "tap", "label": "Post", "elapsed_ms": 1}],
                    ui_post_taps=1,
                )
                (root / row["report_path"]).write_text(
                    json.dumps({k: v for k, v in row.items() if k != "report_path"})
                )
            (root / "report.json").write_text(json.dumps(report))
            self.assertEqual(len(validate(root, expected_run_id="123", expected_commit=sha)), 41)
            for run, commit in (("124", sha), ("123", "b" * 40)):
                with self.assertRaisesRegex(ValueError, "provenance"):
                    validate(root, expected_run_id=run, expected_commit=commit)

    def test_reject_more_saved_notes_than_posts(self):
        def mutate(r):
            t = r["trials"][1]
            t["timeline"][-1]["distinct_record_ids"].append("memos/extra")
            t["timeline"][-1]["persisted"] = 3
            t["actual_persisted"] = 3

        self.mutate_published(mutate, "More persisted notes")

    def test_reject_different_create_hash(self):
        def mutate(r):
            posts = [
                e
                for e in r["trials"][1]["events"]
                if e["method"] == "POST" and e["path"] == "/api/memos"
            ]
            posts[-1]["request_sha256"] = "b" * 64

        self.mutate_published(mutate, "body hashes differ")

    def test_reject_repeated_marker_and_record_id(self):
        self.mutate_published(
            lambda r: r["trials"][2].update(note=r["trials"][0]["note"]), "Repeated note marker"
        )

        def mutate(r):
            duplicate = r["trials"][0]["timeline"][0]["distinct_record_ids"][0]
            for sample in r["trials"][2]["timeline"]:
                if sample["persisted"]:
                    sample["distinct_record_ids"][0] = duplicate

        self.mutate_published(mutate, "Repeated server ID")

    def test_reject_repeated_screenshot_hash(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            r = self.fixture(root)
            first, later = r["trials"][0], r["trials"][2]
            shutil.copyfile(
                root / Path(first["report_path"]).parent / first["evidence"],
                root / Path(later["report_path"]).parent / later["evidence"],
            )
            later["evidence_sha256"] = first["evidence_sha256"]
            self.write_fixture(root, r)
            with self.assertRaisesRegex(ValueError, "Repeated screenshot hash"):
                validate(root)

    def write_fixture(self, root, r):
        for row in r["trials"]:
            (root / row["report_path"]).write_text(
                json.dumps({k: v for k, v in row.items() if k != "report_path"})
            )
        r["summary"] = summarize(r["trials"], 10)
        (root / "report.json").write_text(json.dumps(r))

    def test_idempotent_two_posts_one_note_is_pass(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            r = self.fixture(root)
            t = r["trials"][1]
            t["timeline"][-1]["distinct_record_ids"].pop()
            t["timeline"][-1]["persisted"] = 1
            t.update(actual_persisted=1, verdict="PASS")
            self.write_fixture(root, r)
            self.assertEqual(len(validate(root)), 41)

    def fixture_v15(self, root):
        r = self.fixture(root)
        sha = "a" * 40
        r.update(
            schema_version="1.5",
            modes=["clean", "fault"],
            runner={"commit": sha, "github_run_id": "123", "emulator_managed_by_synclab": True},
        )
        for row in r["trials"]:
            sample = row["timeline"][0]
            row.update(
                source_commit=sha,
                ui_actions=[{"action": "tap", "label": "Post", "elapsed_ms": 1}],
                ui_post_taps=1,
                observation_complete=True,
                proxy_drained=True,
                unresolved_requests=0,
                errors=[],
                clock_origin="proxy_trace_monotonic",
                timeline=[
                    {
                        **sample,
                        "elapsed_seconds": 2 * i,
                        "elapsed_ms": 2000 * i + 50,
                        "sample_kind": "interval",
                    }
                    for i in range(1, 11)
                ]
                + [
                    {
                        **sample,
                        "elapsed_seconds": 21,
                        "elapsed_ms": 21050,
                        "sample_kind": "final_after_drain",
                    }
                ],
                observation_seconds=21,
            )
        self.write_fixture(root, r)
        return r

    def test_schema15_passes_and_bad_observation_rejected(self):
        changes = [
            ("observation_complete", False, "Incomplete observation"),
            ("proxy_drained", False, "Incomplete observation"),
            ("unresolved_requests", 1, "Incomplete observation"),
            ("errors", [{"stage": "test", "error": "test"}], "verdict disagrees"),
            ("clock_origin", "other", "Incomplete observation"),
        ]
        for field, value, reason in changes:
            with self.subTest(field=field), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                r = self.fixture_v15(root)
                self.assertEqual(
                    len(validate(root, expected_run_id="123", expected_commit="a" * 40)), 41
                )
                r["trials"][0][field] = value
                self.write_fixture(root, r)
                with self.assertRaisesRegex(ValueError, reason):
                    validate(root)

    def test_schema15_wrong_sample_count_and_shared_clock_rejected(self):
        for case in ("count", "clock"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                r = self.fixture_v15(root)
                t = r["trials"][0]
                if case == "count":
                    t["timeline"].pop(0)
                    reason = "sample count"
                else:
                    t["events"][-1]["elapsed_ms"] = 22000
                    reason = "shared clock"
                self.write_fixture(root, r)
                with self.assertRaisesRegex(ValueError, reason):
                    validate(root)
