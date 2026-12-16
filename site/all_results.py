"""Project published, question-matched results into the report components."""
from __future__ import annotations

import math
from collections import Counter

from charts import E, not_free_tag, pct, standings_chart, standings_row
from stats import reasoning_label

GROUPS = {
    "nous-portal-free-models-v060-2026-10": "Nous Portal",
    "frontier-models-v070-2026-12": "Frontier plans",
}


def collect(reports: list[dict], roles: list[dict], catalog: dict) -> tuple[list[dict], list[str]]:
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
        evaluator = (board.get("scorer_provenance") or {}).get("evaluator_version") or attestation["evaluator"]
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
                             group=GROUPS.get(report["slug"], report["label"]),
                             number=report["number"], source=source, evaluator=evaluator,
                             version=f'v{board["benchmark_version"]}',
                             rate=metrics.get("full_contract_pass_rate"), hard=metrics.get("hard_failure_rate"),
                             status_tag=not_free_tag(name, report.get("not_free_as_of", {})), counts=counts))
    # Use the prior report/name/setting order only when both saved rates tie.
    rows.sort(key=lambda m: (-m["rate"] if m["rate"] is not None else math.inf,
                             m["hard"] if m["hard"] is not None else math.inf,
                             m["number"], m["name"].casefold(), m["setting"]))
    return rows, excluded


def standings(rows: list[dict]) -> str:
    chart_rows = []
    for m in rows:
        group_class = ' tag-portal' if m["group"] == "Nous Portal" else ''
        name = (f'<b>{E(m["name"])}</b>{m["status_tag"]}<span class="fr-meta">'
                f'<span class="tag{group_class}">{E(m["group"])}</span> '
                f'{E(m["effort"])} &middot; {E(m["version"])} &middot; {m["source"]}</span>')
        mark = f'<span class="fr-bar" style="width:{pct(m["rate"], 2)}"></span>' if m["rate"] is not None else ""
        rate = pct(m["rate"]) if m["rate"] is not None else "&mdash;"
        hard = pct(m["hard"]) if m["hard"] is not None else "&mdash;"
        chart_rows.append(standings_row(name, mark, f'<b>{rate}</b><small>{hard} hard failures</small>'))
    return standings_chart(chart_rows, 1.0,
        "Frontier plans are the Claude and ChatGPT plans used in Report 03. Nous Portal rows are from the free-model pool "
        "tested in Report 02; a status label records a later free-list check, not current availability.", ranked=False)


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
    headers = ("Model", "Pass rate", "Hard failures", "Requested effort", "Benchmark", "Source", "Scoring")
    head = "".join(f'<th scope="col">{text}</th>' for text in headers)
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
                    + "".join(f'<td class="num">{score}</td>' for score in scores)
                    + f'<td>{effort}</td><td>{E(m["version"])}</td><td>{m["source"]}</td><td>{E(m["evaluator"])}</td>'
                    + "".join(f'<td class="num">{count}</td>' for count in counts) + '</tr>')
    return head, "".join(body)
