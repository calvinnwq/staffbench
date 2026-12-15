"""Bind a historical execution seal to the active, pinned scorer release."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

try:
    from evaluate_task import ORACLE_VERSION
    from release_lock import LOCK_PATH, SHARED_ARTIFACT_PATHS, expected_release_artifact_paths, load_release_lock
    from replay_task import INPUT_COMPOSITION_VERSION, compose_model_input
except ImportError:  # pragma: no cover - package-style import
    from scripts.evaluate_task import ORACLE_VERSION
    from scripts.release_lock import LOCK_PATH, SHARED_ARTIFACT_PATHS, expected_release_artifact_paths, load_release_lock
    from scripts.replay_task import INPUT_COMPOSITION_VERSION, compose_model_input


class RevisionError(ValueError):
    """A required revision binding could not be established."""


def _fingerprint(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


class PinnedRelease:
    def __init__(self, repo: Path, label: str, commit: Any, fingerprint: Any):
        if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise RevisionError(f"{label} seal requires a full Git commit SHA")
        self.repo = repo
        self.label = label
        self.commit = commit
        content = self.blob("data/release-artifact-lock.json")
        self.fingerprint = _fingerprint(content)
        if self.fingerprint != fingerprint:
            raise RevisionError(f"{label} seal fingerprint does not match the pinned lock")
        self.lock = json.loads(content)
        if (self.lock.get("benchmark_id"), self.lock.get("lock_version")) != ("staffbench", "1"):
            raise RevisionError(f"{label} seal has an unsupported identity or format")

    def blob(self, path: str) -> bytes:
        try:
            return subprocess.run(
                ["git", "--no-replace-objects", "show", "--no-textconv", f"{self.commit}:{path}"],
                cwd=self.repo, capture_output=True, check=True,
            ).stdout
        except (OSError, subprocess.CalledProcessError) as exc:
            raise RevisionError(f"{self.label} seal is missing {path} at {self.commit}; use a full clone") from exc

    def artifact(self, entry: dict, path: str) -> bytes:
        content = self.blob(path)
        if entry["path"] != path or entry["sha256"] != _fingerprint(content):
            raise RevisionError(f"{self.label} seal does not verify {path}")
        return content

    def shared(self, key: str) -> bytes:
        return self.artifact(self.lock["shared"][key], SHARED_ARTIFACT_PATHS[key])


def verify_revision(repo: Path, spec: dict, staging: Path) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    execution = PinnedRelease(repo, "historical execution", spec.get("execution_commit"), spec.get("execution_lock"))
    scorer_lock = load_release_lock()
    scorer_fingerprint = _fingerprint(LOCK_PATH.read_bytes())
    if scorer_fingerprint != spec.get("scorer_lock"):
        raise RevisionError("scorer seal fingerprint does not match the report's pinned lock")
    old_tasks, scorer_tasks = execution.lock["tasks"], scorer_lock["tasks"]
    if set(old_tasks) != set(scorer_tasks):
        raise RevisionError("model-facing task sets differ between the execution and scorer seals")

    def active_bytes(entry: dict, path: str) -> bytes:
        content = (repo / path).read_bytes()
        if entry["path"] != path or entry["sha256"] != _fingerprint(content):
            raise RevisionError(f"active scorer artifact does not match the pinned scorer seal: {path}")
        return content

    historical_harness = _fingerprint(execution.shared("hermes_adapter"))
    historic_ledger = _fingerprint(execution.shared("ledger"))
    bindings = {}
    for task_id, task in old_tasks.items():
        paths = expected_release_artifact_paths(task_id)
        old, new = task["artifacts"], scorer_tasks[task_id]["artifacts"]
        old_manifest = json.loads(execution.artifact(old["manifest"], paths["manifest"]))
        new_manifest = json.loads(active_bytes(new["manifest"], paths["manifest"]))
        if old_manifest.get("allowed_tools") != [] or new_manifest.get("allowed_tools") != []:
            raise RevisionError(f"{task_id}: model-facing tool surface must be the sealed empty list in both releases")
        for key in ("prompt", "fixture", "output_schema"):
            if execution.artifact(old[key], paths[key]) != active_bytes(new[key], paths[key]):
                raise RevisionError(f"{task_id}: model-facing {key} bytes differ between the execution and scorer seals")
        active_bytes(new["oracle"], paths["oracle"])
        if new_manifest["evaluator"]["version"] != ORACLE_VERSION:
            raise RevisionError(f"{task_id}: active evaluator version does not match the pinned scorer seal")
        bindings[task_id] = {
            "release_lock_fingerprint": execution.fingerprint,
            "ledger_fingerprint": historic_ledger,
            "harness_fingerprint": historical_harness,
            "evaluator_version": old_manifest["evaluator"]["version"],
            "input_composition_version": INPUT_COMPOSITION_VERSION,
            "input_fingerprint": _fingerprint(compose_model_input(
                *(repo / paths[key] for key in ("prompt", "fixture", "output_schema"))
            )),
            **{f"{field}_fingerprint": old[key]["sha256"] for field, key in (
                ("task_manifest", "manifest"), ("oracle", "oracle"), ("evaluator", "evaluator"),
                ("run_record_schema", "run_record_schema"), ("output_schema", "output_schema"),
                ("prompt", "prompt"), ("fixture", "fixture"),
            )},
        }
    for key in ("ledger", "leaderboard_policy", "leaderboard_policy_schema", "run_record_schema",
                "leaderboard_input_schema", "model_roster_schema"):
        dest = staging / SHARED_ARTIFACT_PATHS[key]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(execution.shared(key))
    return bindings, {
        "benchmark_version": scorer_lock["benchmark_version"],
        "evaluator_version": ORACLE_VERSION,
        "release_lock_fingerprint": scorer_fingerprint,
    }
