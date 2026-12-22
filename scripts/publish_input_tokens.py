#!/usr/bin/env python3
"""Publish mean input tokens per attempt as results/<slug>/input-tokens.json.

A published leaderboard already carries each run's time and output tokens, but not its input
tokens, which the site needs to estimate cost. This reads the saved run records behind one
leaderboard, checks that they are exactly its published runs, and writes only the averages.
Input counts include tokens the provider served from or wrote to its cache. No model is called.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TokenError(ValueError):
    """The saved records cannot describe the published results."""


def _count(usage: dict, field: str, *, required: bool = False) -> int:
    value = usage.get(field)
    if value is None and not required:
        return 0
    if type(value) is not int or value < 0:
        raise TokenError(f"a saved run has no usable {field}")
    return value


def summarize(board: dict, manifest: dict, root: Path) -> dict:
    """Mean input tokens over each setting's comparable runs."""
    if manifest.get("snapshot_id") != board["input_snapshot_id"]:
        raise TokenError("the input manifest and the published leaderboard describe different snapshots")
    published: Counter = Counter()
    comparable: set = set()
    for model in board["models"]:
        for cell in model["task_cells"]:
            clean = [run for run in cell["runs"] if not run["scoring_basis"].startswith("excluded")]
            if len(clean) != cell["comparable_runs"]:
                raise TokenError(f"{model['model_id']} {cell['task_id']}: cannot tell which runs are comparable")
            for run in cell["runs"]:
                key = (model["model_id"], model.get("reasoning"), cell["task_id"], run["latency_ms"], run["output_tokens"])
                published[key] += 1
                if run in clean:
                    comparable.add(key)
    saved: Counter = Counter()
    inputs = defaultdict(list)
    for item in manifest["runs"]:
        record = json.loads((root / item["record_path"]).read_text(encoding="utf-8"))
        usage = record.get("usage") or {}
        setting = (record["model_resolved"] or record["model_requested"], item.get("reasoning"))
        key = (*setting, record["task_id"], record["latency_ms"], usage.get("output_tokens"))
        saved[key] += 1
        if key in comparable:
            inputs[setting].append(_count(usage, "input_tokens", required=True)
                                   + _count(usage, "cache_read_tokens") + _count(usage, "cache_write_tokens"))
    if saved != published:
        raise TokenError("the saved records are not exactly the published runs")
    models = []
    for (model_id, reasoning), values in sorted(inputs.items(), key=lambda row: (row[0][0], row[0][1] or "")):
        row = {"model_id": model_id, "runs": len(values), "mean_input_tokens": round(sum(values) / len(values), 6)}
        if reasoning is not None:
            row["reasoning"] = reasoning
        models.append(row)
    return {"input_snapshot_id": board["input_snapshot_id"], "models": models}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--slug", required=True, help="report whose published leaderboard to describe")
    parser.add_argument("--input", type=Path, required=True, help="private leaderboard-input.json behind that leaderboard")
    parser.add_argument("--root", type=Path, required=True, help="folder that the manifest's record paths start from")
    parser.add_argument("--results-root", type=Path, default=ROOT / "results")
    args = parser.parse_args(argv)
    folder = args.results_root / args.slug
    try:
        board = json.loads((folder / "leaderboard.json").read_text(encoding="utf-8"))
        document = summarize(board, json.loads(args.input.read_text(encoding="utf-8")), args.root)
    except (OSError, KeyError, ValueError) as exc:
        print(f"publish failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    target = folder / "input-tokens.json"
    target.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{target.relative_to(args.results_root)}: {len(document['models'])} settings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
