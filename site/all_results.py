"""Project published, question-matched results into the report components."""
from __future__ import annotations

import math
from collections import Counter

from charts import E, join_and, not_free_tag, pct, tradeoff
from efficiency import dollars, measure
from stats import frontier, reasoning_label

GROUPS = {
    "nous-portal-free-models-v060-2026-10": "Nous Portal",
    "frontier-models-v070-2026-12": "Frontier models",
}


def collect(reports: list[dict], roles: list[dict], catalog: dict,
            prices: dict | None = None) -> tuple[list[dict], list[str]]:
    rows, excluded = [], []
    for report in reports:
        board = report.get("public_board")
        if board is None:
            continue
        source = f'<a href="../reports/{E(report["slug"])}/">Report {report["number"]:02d}</a>'
        attestation = catalog["releases"].get(board.get("release_lock_fingerprint"))
        if attestation is None:
            excluded.append(f'<li>{source} has no verified input match.</li>')
            continue
        if attestation["questions"] != catalog["reference"]:
            answer_format = ": it did not show models the required answer format" if report["slug"] == "nous-portal-free-models-2026-10" else ""
            excluded.append(f'<li>{source} uses different model-facing inputs{answer_format}.</li>')
            continue
        scoring = board.get("scorer_provenance")
        scorer_lock = scoring["release_lock_fingerprint"] if scoring else board["release_lock_fingerprint"]
        evaluator = scoring["evaluator_version"] if scoring else attestation["evaluator"]
        if scorer_lock != catalog["ranking_scorer"] or evaluator != catalog["releases"][scorer_lock]["evaluator"]:
            excluded.append(f'<li>{source} was not scored with the ranking scorer.</li>')
            continue
        for model in board["models"]:
            tasks = {c["task_id"]: c for c in model["task_cells"]}
            if not (model.get("coverage", {}).get("attempted_runs", 0) or any(c["comparable_runs"] for c in tasks.values())):
                continue
            name = report["models"][model["model_id"]]
            setting = model["reasoning"] if "reasoning" in model else report["reasoning"]
            counts = {}
            for role in roles:
                cells = [tasks[t] for t in role["task_ids"]]
                counts[role["id"]] = (sum(c["comparable_full_contract_pass_runs"] for c in cells),
                                      sum(c["comparable_runs"] for c in cells))
            metrics = model.get("metrics", {})
            rows.append(dict(name=name, setting=setting, effort=reasoning_label(setting),
                             run_date=report["resolved_run_dates"][model["model_id"], model.get("reasoning", "")],
                             group=GROUPS.get(report["slug"], report["label"]),
                             number=report["number"], source=source, evaluator=evaluator,
                             version=f'v{board["benchmark_version"]}',
                             rate=metrics.get("full_contract_pass_rate"), hard=metrics.get("hard_failure_rate"),
                             not_free=report.get("not_free_as_of", {}).get(name),
                             status_tag=not_free_tag(name, report.get("not_free_as_of", {})), counts=counts,
                             **measure(model, report.get("input_tokens"), prices)))
    rank_rows(rows)
    return rows, excluded


def rank_rows(rows: list[dict]) -> None:
    """Order rows in place. Equal scores share a rank; cost only orders rows inside a tie."""
    def score(m: dict) -> tuple[float, float]:
        return (-m["rate"] if m["rate"] is not None else math.inf, m["hard"] if m["hard"] is not None else math.inf)

    rows.sort(key=lambda m: (score(m), m["cost"] if m["cost"] is not None else math.inf,
                             m["number"], m["name"].casefold(), m["setting"]))
    for position, row in enumerate(rows, 1):
        previous = rows[position - 2] if position > 1 else None
        tied = previous is not None and score(previous) == score(row)
        row["rank"] = None if row["rate"] is None else previous["rank"] if tied else position


def _seconds(m: dict) -> str:
    return "&mdash;" if m["seconds"] is None else f'{m["seconds"]:.1f}s'


def _whole(value: float | None) -> str:
    return "&mdash;" if value is None else f"{value:,.0f}"


def _cost(m: dict, key: str) -> str:
    if m[key] is not None:
        return dollars(m[key])
    return "&mdash;" if m["priced"] else "no list price"


def tradeoffs(rows: list[dict], checked_on: str) -> str:
    """Score against time, then score against estimated cost, where the data exists."""
    def keys(on: str, off: str) -> str:
        return (f'<span class="key"><i class="k-on"></i>{on}</span>'
                f'<span class="key"><i class="k-off"></i>{off}</span>\n    ')

    figures = []
    timed = [m for m in rows if m["rate"] is not None and m["seconds"] is not None]
    if timed:
        figures.append(tradeoff(timed, frontier(timed, "seconds"), "seconds", slug="time",
            title="Score against time", axis="median time per task (log scale) \u2192 slower",
            tick=lambda t: f"{t:g}s", detail=lambda m: f'{m["seconds"]:.1f}s median per task',
            caption=keys("best score at that speed", "matched or beaten by a faster setting")
            + "The score axis does not start at zero."))
    priced = [m for m in rows if m["rate"] is not None and m["cost"] is not None]
    if priced:
        missing = sum(not m["priced"] for m in rows)
        left_out = f" Settings with no list price are not shown: {missing}." if missing else ""
        figures.append(tradeoff(priced, frontier(priced, "cost"), "cost", slug="cost",
            title="Score against estimated cost",
            axis="estimated US dollars per task (log scale) \u2192 more expensive",
            tick=lambda t: f"${t:g}", detail=lambda m: f'{dollars(m["cost"])} per task at list price',
            caption=keys("best score at that cost", "matched or beaten by a cheaper setting")
            + f"List prices checked {E(checked_on)}, not what these runs were charged.{left_out}"))
    return f'<div class="tradeoffs">{"".join(figures)}</div>' if figures else ""


def standings(rows: list[dict]) -> str:
    """One line per setting. Units live in the headings so the numbers line up for comparison."""
    head = ('<th scope="col" class="num">Rank</th><th scope="col">Model</th>'
            '<th scope="col" class="num">Full pass</th><td class="bd-bar"></td>'
            '<th scope="col" class="num bd-x">Hard failures</th><th scope="col" class="num">Median time</th>'
            '<th scope="col" class="num bd-x">Tok/s</th><th scope="col" class="num">Est. cost per task</th>'
            '<th scope="col" class="bd-x">Source</th>')
    body = []
    for m in rows:
        rate, hard = (pct(m[key]) if m[key] is not None else "&mdash;" for key in ("rate", "hard"))
        bar = f'<i style="width:{pct(m["rate"], 2)}"></i>' if m["rate"] is not None else ""
        cost = f'${m["cost"]:.4f}' if m["cost"] is not None else "&mdash;"
        mark = "&nbsp;&dagger;" if m["not_free"] else ""
        body.append(f'<tr><td class="num bd-rank">{m["rank"] or "&mdash;"}</td>'
                    f'<th scope="row"><b>{E(m["name"])}</b>{mark} <span class="bd-effort">{E(m["effort"])}</span></th>'
                    f'<td class="num bd-rate">{rate}</td><td class="bd-bar" aria-hidden="true"><span>{bar}</span></td>'
                    f'<td class="num bd-x">{hard}</td><td class="num">{_seconds(m)}</td>'
                    f'<td class="num bd-x">{_whole(m["tok_s"])}</td><td class="num">{cost}</td>'
                    f'<td class="bd-x">{m["source"]}</td></tr>')
    notes = ["Each row is one model and requested effort setting."]
    notes += [f"Report {number:02d}: {E(group)}." for number, group in sorted({(m["number"], m["group"]) for m in rows})]
    if any(not m["priced"] for m in rows):
        notes.append("A dash under cost means no paid listing was found, not that the model is free.")
    days: dict[str, list[str]] = {}
    for m in rows:
        if m["not_free"] and m["name"] not in days.setdefault(m["not_free"], []):
            days[m["not_free"]].append(m["name"])
    if days:
        notes.append("&dagger; No longer free when checked: "
                     + "; ".join(f"{E(join_and(names))} ({E(day)})" for day, names in days.items()) + ".")
    return f'''
  <figure class="board" aria-labelledby="board-cap">
    <table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>
    <figcaption id="board-cap">{" ".join(notes)}</figcaption>
  </figure>'''


def role_rows(rows: list[dict], roles: list[dict]) -> dict:
    labels = [f'{m["name"]} · {m["effort"]}' for m in rows]
    counts = Counter(labels)
    by_role = {}
    for role in roles:
        items = [(label if counts[label] == 1 else f'{label} · Report {m["number"]:02d}', *m["counts"][role["id"]])
                 for m, label in zip(rows, labels)]
        by_role[role["id"]] = sorted(items, key=lambda r: -(r[1] / r[2]) if r[2] else math.inf)
    return by_role


def table_data(rows: list[dict], roles: list[dict]) -> tuple[str, str]:
    headers = ("Model", "Rank", "Pass rate", "Hard failures")
    measures = ("Median time", "Tok/s", "Input tokens", "Output tokens", "Est. cost per task", "Est. cost per pass")
    context = ("Requested effort", "Run date", "Benchmark", "Source", "Scoring")
    head = "".join(f'<th scope="col">{text}</th>' for text in headers + measures + context)
    head += "".join(f'<th scope="col" class="num" aria-label="{E(role["name"])}">'
                    f'<abbr title="{E(role["name"])}">{E(role["code"])}</abbr></th>' for role in roles)
    body = []
    for m in rows:
        effort = E(m["effort"])
        role_counts = [m["counts"][role["id"]] for role in roles]
        counts = [f"{k}/{n}" if n else "&mdash;" for k, n in role_counts]
        scores = [pct(v) if v is not None else "&mdash;" for v in (m["rate"], m["hard"])]
        body.append(f'<tr><th scope="row">{E(m["name"])}<small class="comparison-setting">{effort}</small>'
                    f'{m["status_tag"]}</th>'
                    + f'<td class="num">{m["rank"] or "&mdash;"}</td>'
                    + "".join(f'<td class="num">{score}</td>' for score in scores)
                    + "".join(f'<td class="num">{value}</td>' for value in (
                        _seconds(m), _whole(m["tok_s"]), _whole(m["input_tokens"]), _whole(m["output_tokens"]),
                        _cost(m, "cost"), _cost(m, "pass_cost")))
                    + f'<td>{effort}</td><td>{E(m["run_date"])}</td><td>{E(m["version"])}</td>'
                    + f'<td>{m["source"]}</td><td>{E(m["evaluator"])}</td>'
                    + "".join(f'<td class="num">{count}</td>' for count in counts) + '</tr>')
    return head, "".join(body)
