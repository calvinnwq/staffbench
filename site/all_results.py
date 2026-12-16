"""Render a side-by-side view of reports with verified identical questions."""
from __future__ import annotations

from charts import E, not_free_tag, pct
from stats import reasoning_label


def _row(report: dict, board: dict, model: dict, source: str, evaluator: str, roles: list[dict]) -> str:
    name = report["models"][model["model_id"]]
    tag = not_free_tag(name, report.get("not_free_as_of", {}))
    setting = model["reasoning"] if "reasoning" in model else report["reasoning"]
    effort = E(reasoning_label(setting))
    sticky_setting = f'<small class="comparison-setting">{effort}</small>' if "reasoning" in model else ""
    metrics = model.get("metrics", {})
    scores = [pct(v) if v is not None else "&mdash;"
              for v in (metrics.get("full_contract_pass_rate"), metrics.get("hard_failure_rate"))]
    tasks = {c["task_id"]: c for c in model["task_cells"]}
    counts = []
    for role in roles:
        cells = [tasks[t] for t in role["task_ids"]]
        passes = sum(c["comparable_full_contract_pass_runs"] for c in cells)
        comparable = sum(c["comparable_runs"] for c in cells)
        counts.append(f"{passes}/{comparable}" if comparable else "&mdash;")
    return (f'<tr><th scope="row">{E(name)}{sticky_setting}{tag}</th>'
            + "".join(f'<td class="num">{score}</td>' for score in scores)
            + f'<td>{effort}</td><td>v{E(board["benchmark_version"])}</td>'
            + f'<td>{source}</td><td>{E(evaluator)}</td>'
            + "".join(f'<td class="num">{count}</td>' for count in counts) + '</tr>')


def results_section(reports: list[dict], roles: list[dict], catalog: dict) -> str:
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
            excluded.append(f'<li>{source} uses different model-facing inputs.</li>')
            continue
        evaluator = (board.get("scorer_provenance") or {}).get("evaluator_version") or attestation["evaluator"]
        for model in sorted(board["models"], key=lambda m: (report["models"][m["model_id"]].casefold(), m.get("reasoning", ""))):
            if model.get("coverage", {}).get("attempted_runs", 0) or any(c["comparable_runs"] for c in model["task_cells"]):
                rows.append(_row(report, board, model, source, evaluator, roles))

    notes = f'<h3>Not included</h3><ul>{"".join(excluded)}</ul>' if excluded else ""
    if not rows:
        return f'<p>No published results have a verified match for this set of questions.</p>{notes}'
    headers = ("Model", "Pass rate", "Hard failures", "Requested effort", "Benchmark", "Source", "Scoring")
    head = "".join(f'<th scope="col">{text}</th>' for text in headers)
    head += "".join(f'<th scope="col" class="num" aria-label="{E(role["name"])}">'
                    f'<abbr title="{E(role["name"])}">{E(role["code"])}</abbr></th>' for role in roles)
    return f'''<h2 id="published-results">Published results <span class="comparison-count">{len(rows)} model settings</span></h2>
    <p id="comparison-key" class="comparison-key">Rows are grouped by report, then by model name. Pass rates weight tasks equally. Hard failures are comparable runs with a serious failure, such as an invented confirmation. Role cells show full passes out of comparable attempts, usually six. Scroll the table for all roles.</p>
    <div class="tbl-wrap" role="region" aria-labelledby="published-results" aria-describedby="comparison-key" tabindex="0">
      <table class="tbl comparison-table"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>
    </div>
    <div class="comparison-notes">
      <p>Effort is the requested setting; it does not measure how much reasoning a provider used. See each source report for provider caveats, infrastructure exclusions and any earlier scoring revision.</p>
      <p>Portal labels show the dates an earlier report checked free-list status, not removal dates or current availability.</p>
      {notes}
    </div>'''
