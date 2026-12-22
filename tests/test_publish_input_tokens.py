"""Tests for publishing average input tokens from saved run records."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import publish_input_tokens as tokens  # noqa: E402


class InputTokens(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        published, self.manifest = [], {"snapshot_id": "snap", "runs": []}
        for n, (basis, cached) in enumerate((("strict-json", 0), ("strict-json", 60), ("excluded-infrastructure", 0))):
            record = {"model_requested": "m", "model_resolved": "m", "task_id": "T-01", "latency_ms": 100 + n,
                      "usage": {"input_tokens": 100, "output_tokens": 5, "cache_read_tokens": cached}}
            (self.root / f"{n}.json").write_text(json.dumps(record))
            self.manifest["runs"].append({"record_path": f"{n}.json", "reasoning": "high"})
            published.append({"latency_ms": 100 + n, "output_tokens": 5, "scoring_basis": basis})
        self.board = {"input_snapshot_id": "snap", "models": [{"model_id": "m", "reasoning": "high", "task_cells": [
            {"task_id": "T-01", "comparable_runs": 2, "runs": published}]}]}

    def test_averages_comparable_runs_and_counts_cached_input(self):
        got = tokens.summarize(self.board, self.manifest, self.root)
        self.assertEqual(got, {"input_snapshot_id": "snap", "models": [
            {"model_id": "m", "reasoning": "high", "runs": 2, "mean_input_tokens": 130.0}]})

    def test_refuses_records_that_are_not_the_published_runs(self):
        self.manifest["runs"].pop()
        with self.assertRaisesRegex(tokens.TokenError, "not exactly the published runs"):
            tokens.summarize(self.board, self.manifest, self.root)


if __name__ == "__main__":
    unittest.main()
