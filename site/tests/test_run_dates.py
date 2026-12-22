"""Run date attribution through the report and combined site build."""
import json
import re

from helpers import ALPHA, ALPHA_SLUG, BuildCase, build

QUILL = "acme/quill-1"
LARK = "orbit/lark-2"


class SettingRunDates(BuildCase):
    def setUp(self):
        super().setUp()
        self.reports = self.reports_copy()
        self.config_path = self.reports / ALPHA_SLUG / "report.json"
        self.config = json.loads(self.config_path.read_text())
        self.config["reasoning"] = ["medium", "high"]
        self.lock = "sha256:" + "1" * 64
        self.leaderboard = self.no_results / ALPHA_SLUG / "leaderboard.json"
        self.leaderboard.parent.mkdir()
        board = json.loads(ALPHA.read_text())
        board["release_lock_fingerprint"] = self.lock
        ranked = board["overall"]["ranked"]
        for row in board["models"] + ranked:
            row["reasoning"] = "high"
        board["models"].append(dict(next(m for m in board["models"] if m["model_id"] == QUILL), reasoning="medium"))
        ranked.append(dict(next(m for m in ranked if m["model_id"] == QUILL), reasoning="medium", rank=len(ranked) + 1))
        self.leaderboard.write_text(json.dumps(board))
        questions = "sha256:" + "2" * 64
        (self.no_results / "model-facing-inputs.json").write_text(json.dumps({
            "reference": questions, "ranking_scorer": self.lock,
            "releases": {self.lock: {"questions": questions, "evaluator": "fixture-oracle"}},
        }))

    def build_config(self, **config):
        self.config_path.write_text(json.dumps(self.config | config))
        return self.build(reports=self.reports, overrides={})[0]

    def test_setting_date_overrides_model_date_on_both_pages(self):
        model_dates = dict.fromkeys(self.config["models"], "15 Dec 2026")
        out = self.build_config(run_dates="15 and 22 Dec 2026", model_run_dates=model_dates,
                                setting_run_dates={QUILL: {"medium": "22 Dec 2026"}})
        combined = self.read(out, "all-results/index.html")
        report = self.read(out, f"reports/{ALPHA_SLUG}/index.html")
        self.assertIn("Models ran on 15 and 22 Dec 2026.", report)
        report_table = report.split('<section id="table"', 1)[1].split('</table>', 1)[0]
        report_rows = dict(re.findall(r'<th scope="row">([^<]+)</th>(.*?)</tr>', report_table))
        combined_rows = dict(re.findall(r'<th scope="row">Quill 1<small class="comparison-setting">'
                                        r'([^<]+)</small>(.*?)</tr>', combined))
        board = combined.split('<section id="standings"', 1)[1].split('</table>', 1)[0]
        standings = re.findall(r'<tr>(<td.*?)</tr>', board, re.S)
        for effort, day in (("medium", "22 Dec 2026"), ("high", "15 Dec 2026")):
            with self.subTest(effort=effort, surface="report table"):
                self.assertIn(f'>{day}</td>', report_rows[f"Quill 1 · {effort}"])
            with self.subTest(effort=effort, surface="combined table"):
                self.assertIn(f'<td>{effort}</td><td>{day}</td>', combined_rows[effort])
            with self.subTest(effort=effort, surface="combined standings"):
                # The compact standings identifies the setting; dates live in the full table.
                self.assertEqual(sum('<b>Quill 1</b>' in row and f'<span class="bd-effort">{effort}</span>' in row
                                     for row in standings), 1)

    def test_setting_date_must_name_a_pair_in_the_leaderboard(self):
        for model, effort in ((LARK, "medium"), (QUILL, "Medium"), ("missing-model", "high")):
            with self.subTest(model=model, effort=effort):
                with self.assertRaisesRegex(build.BuildError, r"setting_run_dates.*no result") as err:
                    self.build_config(setting_run_dates={model: {effort: "22 Dec 2026"}})
                self.assertIn(repr(model), str(err.exception))
                self.assertIn(repr(effort), str(err.exception))
                self.assertFalse((self.tmp / "dist").exists())

    def test_setting_date_requires_real_calendar_date_and_nested_objects(self):
        cases = ((None, "object"), ({}, "object"), ({QUILL: "22 Dec 2026"}, "object"),
                 ({QUILL: {}}, "object"), ({QUILL: {"medium": "31 Feb 2026"}}, "real date"),
                 ({QUILL: {"medium": "2026-12-22"}}, "real date"), ({QUILL: {"medium": 22}}, "real date"))
        for config, message in cases:
            with self.subTest(config=config):
                with self.assertRaisesRegex(build.BuildError, rf"setting_run_dates.*{message}"):
                    self.build_config(setting_run_dates=config)
                self.assertFalse((self.tmp / "dist").exists())

    def test_setting_dates_require_a_leaderboard(self):
        self.leaderboard.unlink()
        with self.assertRaisesRegex(build.BuildError, r"setting_run_dates.*requires.*leaderboard"):
            self.build_config(setting_run_dates={QUILL: {"medium": "22 Dec 2026"}})
        self.assertFalse((self.tmp / "dist").exists())

    def test_legacy_report_uses_its_single_run_date_without_a_new_column(self):
        self.leaderboard.write_text(json.dumps(json.loads(ALPHA.read_text()) | {"release_lock_fingerprint": self.lock}))
        out = self.build_config(reasoning="medium", run_dates="15 Dec 2026")
        self.assertNotIn('<th scope="col">Run date</th>', self.read(out, f"reports/{ALPHA_SLUG}/index.html"))
        self.assertIn('<td>medium</td><td>15 Dec 2026</td>', self.read(out, "all-results/index.html"))
