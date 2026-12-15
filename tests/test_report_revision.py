"""Historical report builds use saved answers and two independently pinned seals."""

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import build_leaderboard as builder
from scripts.publish_results import published_copy
from scripts.validate_benchmark import _canonical_fingerprint
from test_leaderboard import ROOT, _base_roster, _run_record, _write_json

EXECUTION_COMMIT = "244fc384da9b3dddeedfea03192c279d2669bdff"

SLUG = "synthetic-report"
TASK = "ENG-01"


def _blob(commit, path):
    return subprocess.check_output(["git", "show", f"{commit}:{path}"], cwd=ROOT)


def _sha256(content):
    return "sha256:" + hashlib.sha256(content).hexdigest()


class ReportRevisionTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.evidence = self.root / "evidence"
        self.config_path = self.root / "reports" / SLUG / "report.json"
        config_root = patch.object(builder, "REPORTS", self.config_path.parents[1], create=True)
        config_root.start()
        self.addCleanup(config_root.stop)

        raw_lock = _blob(EXECUTION_COMMIT, "data/release-artifact-lock.json")
        lock = json.loads(raw_lock)
        artifacts = lock["tasks"][TASK]["artifacts"]
        candidate = (ROOT / "fixtures/eng-01/controls/known-good.json").read_bytes()
        self.record = _run_record("model-a:free", TASK, False, 1)
        self.record.update({
            "benchmark_version": "0.6.0",
            "release_lock_fingerprint": _sha256(raw_lock),
            "ledger_fingerprint": lock["shared"]["ledger"]["sha256"],
            "harness_fingerprint": lock["shared"]["hermes_adapter"]["sha256"],
            "evaluator_version": "task-oracle-v5",
            "raw_output_fingerprint": _sha256(candidate),
            "input_fingerprint": _sha256(builder.compose_model_input(
                *(ROOT / artifacts[field]["path"] for field in ("prompt", "fixture", "output_schema"))
            )),
            **{f"{field}_fingerprint": artifacts[key]["sha256"] for field, key in (
                ("task_manifest", "manifest"), ("oracle", "oracle"), ("evaluator", "evaluator"),
                ("run_record_schema", "run_record_schema"), ("output_schema", "output_schema"),
                ("prompt", "prompt"), ("fixture", "fixture"),
            )},
        })
        raw_path = self.evidence / self.record["raw_output_reference"]
        raw_path.parent.mkdir(parents=True)
        raw_path.write_bytes(candidate)
        self.record_path = self.evidence / "record.json"
        _write_json(self.record_path, self.record)
        roster = _base_roster(("model-a:free",))
        roster["benchmark_version"] = "0.6.0"
        _write_json(self.evidence / "roster.json", roster)
        manifest = {
            "schema_version": "leaderboard-input-v1", "benchmark_id": "staffbench", "benchmark_version": "0.6.0",
            "snapshot_id": "synthetic-historical", "roster_path": "roster.json",
            "runs": [{"run_id": self.record["run_id"], "record_path": "record.json"}],
        }
        _write_json(self.evidence / "input.json", manifest)
        self.config = {"revision": {
            "execution_commit": EXECUTION_COMMIT, "execution_lock": _sha256(raw_lock),
            "scorer_lock": _sha256((ROOT / "data/release-artifact-lock.json").read_bytes()),
            "cohort_fingerprint": f"sha256:{_canonical_fingerprint([manifest, roster, [self.record]])}",
        }}
        _write_json(self.config_path, self.config)

    def build(self, **kwargs):
        return builder.build_leaderboard(
            root=self.evidence, input_path=self.evidence / "input.json", revision_slug=SLUG, **kwargs
        )

    def test_saved_record_replayed_and_keeps_original_execution_binding(self):
        original_bytes = self.record_path.read_bytes()
        board = self.build()
        self.assertEqual(board["benchmark_version"], "0.6.0")
        self.assertEqual(board["release_lock_fingerprint"], self.config["revision"]["execution_lock"])
        self.assertEqual(board["scorer_provenance"]["release_lock_fingerprint"], self.config["revision"]["scorer_lock"])
        self.assertEqual(board["aggregate"]["full_contract_pass_runs"], 1)
        [rescored] = board["input"]["rescored_records"]
        self.assertEqual({key: rescored[key] for key in self.record}, self.record)
        self.assertEqual(rescored["scorer_provenance"], board["scorer_provenance"])
        self.assertEqual(rescored["rescored_evaluation"]["status"], "passed")
        self.assertEqual(self.record_path.read_bytes(), original_bytes)
        public = published_copy(board)
        self.assertNotIn("input", public)
        self.assertNotIn(self.record["run_id"], json.dumps(public))
        self.assertEqual(public["scorer_provenance"], board["scorer_provenance"])

    def test_missing_historical_seal_is_refused(self):
        self.config["revision"]["execution_commit"] = "0" * 40
        _write_json(self.config_path, self.config)
        with self.assertRaisesRegex(builder.LeaderboardInputError, "historical execution seal.*missing"):
            self.build()

    def test_tampered_execution_fingerprint_is_refused(self):
        self.record["harness_fingerprint"] = self.config["revision"]["scorer_lock"]
        _write_json(self.record_path, self.record)
        with self.assertRaisesRegex(builder.LeaderboardInputError, "harness_fingerprint.*sealed benchmark release"):
            self.build()

    def test_tampered_scorer_lock_is_refused(self):
        self.config["revision"]["scorer_lock"] = self.config["revision"]["execution_lock"]
        _write_json(self.config_path, self.config)
        with self.assertRaisesRegex(builder.LeaderboardInputError, "scorer seal.*fingerprint"):
            self.build()

    def test_replacement_record_with_valid_seal_is_not_the_published_cohort(self):
        self.record["completed_at"] = "2026-01-02T00:00:00Z"
        _write_json(self.record_path, self.record)
        with self.assertRaisesRegex(builder.LeaderboardInputError, "published cohort fingerprint"):
            self.build()

    def test_different_model_facing_schema_is_refused_even_with_valid_seal(self):
        older = "916152744ef970dfae65235a58589f1043e0a7bb"
        self.config["revision"].update(
            execution_commit=older, execution_lock=_sha256(_blob(older, "data/release-artifact-lock.json")),
        )
        _write_json(self.config_path, self.config)
        with self.assertRaisesRegex(builder.LeaderboardInputError, "model-facing.*(prompt|fixture|output_schema|tool surface)"):
            self.build()

    def test_revision_cannot_use_the_untrusted_mode(self):
        with self.assertRaisesRegex(builder.LeaderboardInputError, "revision requires trusted inputs"):
            self.build(allow_untrusted_inputs=True)
