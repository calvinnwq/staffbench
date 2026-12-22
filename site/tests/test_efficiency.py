"""Speed and estimated cost on the all-results page."""
from __future__ import annotations

import json
import re
import shutil
import unittest

from helpers import SITE, BuildCase, build

import all_results
import efficiency

ROOT = SITE.parent
PAGE = "all-results/index.html"
FRONTIER = "frontier-models-v070-2026-12"


def model(runs, rate=0.5):
    return {"model_id": "m", "metrics": {"median_latency_ms": 2000, "full_contract_pass_rate": rate},
            "usage": {"mean_output_tokens": 200.0},
            "task_cells": [{"comparable_runs": 2, "runs": runs}]}


RUNS = [{"latency_ms": 1000, "output_tokens": 100, "scoring_basis": "strict-json"},
        {"latency_ms": 3000, "output_tokens": 300, "scoring_basis": "strict-json"},
        {"latency_ms": 9000, "output_tokens": 9000, "scoring_basis": "excluded-infrastructure"}]
PRICE = {"input_usd_per_million": 2.0, "output_usd_per_million": 10.0}


class Measures(unittest.TestCase):
    def test_speed_and_cost_use_only_comparable_runs(self):
        got = efficiency.measure(model(RUNS), {("m", None): 1000.0}, {"models": {"m": PRICE}})
        self.assertEqual((got["seconds"], got["tok_s"]), (2.0, 100.0))
        self.assertAlmostEqual(got["cost"], 0.004)
        self.assertAlmostEqual(got["pass_cost"], 0.008)

    def test_missing_listing_is_not_free_and_an_unchecked_model_is_refused(self):
        got = efficiency.measure(model(RUNS), {("m", None): 1000.0}, {"models": {"m": None}})
        self.assertEqual((got["cost"], got["priced"]), (None, False))
        with self.assertRaisesRegex(efficiency.EfficiencyError, "add a list price"):
            efficiency.measure(model(RUNS), None, {"models": {}})

    def test_no_passes_has_no_cost_per_pass(self):
        got = efficiency.measure(model(RUNS, rate=0.0), {("m", None): 1000.0}, {"models": {"m": PRICE}})
        self.assertIsNone(got["pass_cost"])

    def test_dollars_keep_two_significant_figures(self):
        self.assertEqual([efficiency.dollars(v) for v in (0.0916, 0.03014, 0.000774, 1.234)],
                         ["$0.092", "$0.030", "$0.00077", "$1.23"])

    def test_prices_must_be_positive_or_null(self):
        with self.assertRaises(efficiency.EfficiencyError):
            efficiency.check_prices({"source": "s", "url": "https://example.org", "checked_on": "2026-12-22",
                                     "models": {"m": dict(PRICE, input_usd_per_million=0)}})


class Ties(unittest.TestCase):
    def test_equal_scores_share_a_rank_and_list_cheapest_first(self):
        rows = [dict(name=name, rate=rate, hard=hard, cost=cost, number=3, setting="high") for name, rate, hard, cost in (
            ("unscored", None, None, 0.001), ("cheap but worse", 0.9, 0.0, 0.001), ("unpriced", 1.0, 0.0, None),
            ("dear", 1.0, 0.0, 0.07), ("cheap", 1.0, 0.0, 0.006), ("more hard failures", 0.9, 0.1, 0.0001))]
        all_results.rank_rows(rows)
        self.assertEqual([(m["name"], m["rank"]) for m in rows], [
            ("cheap", 1), ("dear", 1), ("unpriced", 1), ("cheap but worse", 4), ("more hard failures", 5), ("unscored", None)])


class PublishedPage(BuildCase):
    def build_public(self, results=None):
        return self.build(reports=ROOT / "reports", ledger=ROOT / "data" / "task-ledger.json",
                          results_dir=results or ROOT / "results", overrides={})[0]

    def test_rows_charts_and_table_show_speed_and_cost(self):
        page = self.read(self.build_public(), PAGE)
        sections = dict(re.findall(r'<section id="([^"]+)" class="sec">(.*?)</section>', page, re.S))
        rows = re.findall(r'<tr>(<td.*?)</tr>', sections["standings"], re.S)
        metric_cells = r'<td class="num[^"]*">(.*?)</td>'
        self.assertEqual(len(rows), 30)
        opus_high, = [row for row in rows if '<b>Claude Opus 5.6</b>' in row
                      and '<span class="bd-effort">high</span>' in row]
        self.assertEqual(re.findall(metric_cells, opus_high)[1:], ["100.0%", "0.0%", "9.2s", "120", "$0.0347"])
        self.assertEqual(sum(re.findall(metric_cells, row)[-1] == "&mdash;" for row in rows), 6)
        self.assertIn("no paid listing was found, not that the model is free", sections["standings"])
        self.assertEqual(sections["speed-cost"].count("<circle"), 30 + 24)
        self.assertIn("Settings with no list price are not shown: 6.", sections["speed-cost"])
        fable = re.search(r'<tr><th scope="row">Claude Fable 5\.2<small[^>]*>high</small>.*?</tr>', sections["table"], re.S)
        self.assertIn('<td class="num">15.3s</td><td class="num">102</td><td class="num">1,920</td>'
                      '<td class="num">1,906</td><td class="num">$0.092</td><td class="num">$0.095</td>', fable.group())
        self.assertIn("not what the runs were charged", sections["method"])

    def test_input_tokens_for_other_results_stop_the_build(self):
        results = self.tmp / "results"
        shutil.copytree(ROOT / "results", results)
        path = results / FRONTIER / "input-tokens.json"
        document = json.loads(path.read_text())
        document["models"].pop()
        path.write_text(json.dumps(document))
        with self.assertRaisesRegex(build.BuildError, "do not cover exactly the published settings"):
            self.build_public(results)


if __name__ == "__main__":
    unittest.main()
