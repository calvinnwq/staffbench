"""Speed and estimated list-price cost for published settings. Reporting only, never ranked."""
from __future__ import annotations

import math
from datetime import date

TOLERANCE = 1e-5


class EfficiencyError(ValueError):
    """Speed or cost inputs that do not describe the published results."""


def _number(value, *, positive: bool = False) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
            and (value > 0 if positive else value >= 0))


def check_prices(prices: dict) -> dict:
    """Validate results/list-prices.json. A null model entry means no paid listing was found."""
    if not isinstance(prices, dict) or not isinstance(prices.get("models"), dict):
        raise EfficiencyError("list prices need a models object")
    if not all(isinstance(prices.get(key), str) and prices[key].strip() for key in ("source", "url")):
        raise EfficiencyError("list prices need a source and url")
    try:
        date.fromisoformat(prices["checked_on"])
    except (KeyError, TypeError, ValueError):
        raise EfficiencyError("list prices need a real checked_on date") from None
    for model_id, price in prices["models"].items():
        if price is not None and (not isinstance(price, dict) or not all(
                _number(price.get(key), positive=True) for key in ("input_usd_per_million", "output_usd_per_million"))):
            raise EfficiencyError(f"{model_id}: a list price needs positive input and output prices, or null")
    return prices


def check_input_tokens(document: dict, board: dict) -> dict[tuple, float]:
    """Mean input tokens by (model ID, reasoning), refused unless they cover exactly this board."""
    if not isinstance(document, dict) or document.get("input_snapshot_id") != board.get("input_snapshot_id"):
        raise EfficiencyError("input tokens describe a different results snapshot")
    try:
        rows = {(row["model_id"], row.get("reasoning")): row for row in document["models"]}
        runs = {key: row["runs"] for key, row in rows.items()}
        means = {key: row["mean_input_tokens"] for key, row in rows.items()}
    except (KeyError, TypeError):
        raise EfficiencyError("input tokens are malformed") from None
    expected = {(m["model_id"], m.get("reasoning")): sum(c["comparable_runs"] for c in m["task_cells"])
                for m in board["models"]}
    if len(rows) != len(document["models"]) or runs != {key: n for key, n in expected.items() if n}:
        raise EfficiencyError("input tokens do not cover exactly the published settings and runs")
    if not all(_number(value) for value in means.values()):
        raise EfficiencyError("input tokens must be finite and not negative")
    return means


def measure(model: dict, input_tokens: dict[tuple, float] | None, prices: dict | None) -> dict:
    """Time, effective tok/s, tokens and estimated cost for one published setting.

    Effective tok/s is total output tokens over total time, so setup and network time count.
    Unknown values are None. `priced` is False only when a price check found no paid listing.
    """
    out = dict.fromkeys(("seconds", "tok_s", "input_tokens", "output_tokens", "cost", "pass_cost"))
    out["priced"] = True
    latency = model["metrics"].get("median_latency_ms")
    out["seconds"] = None if latency is None else latency / 1000
    out["output_tokens"] = (model.get("usage") or {}).get("mean_output_tokens")
    runs = [run for cell in model["task_cells"] for run in cell.get("runs", ())
            if not str(run.get("scoring_basis", "")).startswith("excluded")]
    if runs and all(_number(run.get("latency_ms"), positive=True) and _number(run.get("output_tokens")) for run in runs):
        tokens = sum(run["output_tokens"] for run in runs)
        if out["output_tokens"] is None or abs(tokens / len(runs) - out["output_tokens"]) > TOLERANCE:
            raise EfficiencyError(f"{model['model_id']}: per-run output tokens do not match the published average")
        out["tok_s"] = tokens / (sum(run["latency_ms"] for run in runs) / 1000)
    if input_tokens is not None:
        out["input_tokens"] = input_tokens.get((model["model_id"], model.get("reasoning")))
    if prices is None:
        return out
    if model["model_id"] not in prices["models"]:
        raise EfficiencyError(f"{model['model_id']}: add a list price, or null when there is no paid listing")
    price = prices["models"][model["model_id"]]
    out["priced"] = price is not None
    if price and out["input_tokens"] is not None and out["output_tokens"] is not None:
        out["cost"] = (out["input_tokens"] * price["input_usd_per_million"]
                       + out["output_tokens"] * price["output_usd_per_million"]) / 1_000_000
        rate = model["metrics"].get("full_contract_pass_rate")
        out["pass_cost"] = out["cost"] / rate if rate else None
    return out


def dollars(value: float) -> str:
    """Two significant figures, so small and large task costs stay comparable: $0.092, $0.00077."""
    if value <= 0:
        return "$0"
    return f"${value:.{max(2, 1 - math.floor(math.log10(value)))}f}"
