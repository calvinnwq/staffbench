"""Latest-report ordering and a dated report's scoring update note."""
import hashlib
import json

from helpers import ALPHA, ALPHA_SLUG, BETA_SLUG, BuildCase, build


class ReportUpdates(BuildCase):
    def updated_reports(self, update):
        reports = self.reports_copy()
        path = reports / ALPHA_SLUG / "report.json"
        report = json.loads(path.read_text())
        report["superseded_by"] = update
        path.write_text(json.dumps(report))
        return reports

    def test_home_leads_with_the_highest_numbered_report(self):
        out, _ = self.build()
        page = self.read(out, "index.html")
        self.assertLess(page.index(f'href="reports/{BETA_SLUG}/"'),
                        page.index(f'href="reports/{ALPHA_SLUG}/"'))
        self.assertIn("Results on the same questions are comparable when scored the same way.", page)
        self.assertIn("Report 01 used different questions.", page)

    def test_update_note_links_to_the_new_report_only_on_the_old_report(self):
        reports = self.updated_reports({"slug": BETA_SLUG, "note": "Old scoring did not show the required answer format."})
        out, _ = self.build(reports=reports)
        page = self.read(out, f"reports/{ALPHA_SLUG}/index.html")
        self.assertIn('role="note"', page)
        self.assertIn("Old scoring did not show the required answer format.", page)
        self.assertIn(f'<a href="../{BETA_SLUG}/">See Report 02 for updated results.</a>', page)
        self.assertLess(page.index("Old scoring"), page.index('<h1>'))
        self.assertNotIn("Old scoring", self.read(out, f"reports/{BETA_SLUG}/index.html"))
        self.assertEqual(build.check_output(out, None), [])

    def test_update_note_is_escaped(self):
        reports = self.updated_reports({"slug": BETA_SLUG, "note": "Scored <earlier> & replaced."})
        out, _ = self.build(reports=reports)
        page = self.read(out, f"reports/{ALPHA_SLUG}/index.html")
        self.assertIn("Scored &lt;earlier&gt; &amp; replaced.", page)
        self.assertNotIn("Scored <earlier>", page)

    def test_invalid_or_non_newer_update_target_fails_before_writing(self):
        reports = self.updated_reports({"slug": BETA_SLUG, "note": "Old scoring."})
        path = reports / ALPHA_SLUG / "report.json"
        report = json.loads(path.read_text())
        for value in (None, "missing", {}, {"slug": "unknown", "note": "Old scoring."},
                      {"slug": ALPHA_SLUG, "note": "Old scoring."},
                      {"slug": BETA_SLUG, "note": ""}, {"slug": BETA_SLUG, "note": 3}):
            with self.subTest(value=value):
                report["superseded_by"] = value
                path.write_text(json.dumps(report))
                with self.assertRaisesRegex(build.BuildError, "superseded_by"):
                    self.build(reports=reports)
                self.assertFalse((self.tmp / "dist").exists())

    def test_report_without_update_renders_no_pointer(self):
        out, _ = self.build()
        self.assertNotIn("for updated results", self.read(out, f"reports/{ALPHA_SLUG}/index.html"))


class ReportRevisions(BuildCase):
    def setUp(self):
        super().setUp()
        self.reports = self.reports_copy()
        execution_lock = "sha256:" + "1" * 64
        scorer_lock = "sha256:" + "2" * 64

        old = json.loads(ALPHA.read_text())
        old["release_lock_fingerprint"] = execution_lock
        self.original = (json.dumps(old, indent=1) + "\n").encode()
        self.archive_rel = "revisions/1/leaderboard.json"
        self.archive = self.no_results / ALPHA_SLUG / self.archive_rel
        self.archive.parent.mkdir(parents=True)
        self.archive.write_bytes(self.original)
        self.scorer = {"release_lock_fingerprint": scorer_lock}
        self.board = self.alpha_copy(release_lock_fingerprint=execution_lock, scorer_provenance=self.scorer)
        config = self.reports / ALPHA_SLUG / "report.json"
        report = json.loads(config.read_text())
        report["revision"] = {
            "date": "2026-12-16", "summary": "Re-checked <saved> answers. No models were called again.",
            "archives": ["sha256:" + hashlib.sha256(self.original).hexdigest()],
            "execution_lock": execution_lock, "scorer_lock": scorer_lock,
        }
        config.write_text(json.dumps(report))

    def test_revision_notice_links_to_exact_previous_results(self):
        out, _ = self.build(reports=self.reports, overrides={ALPHA_SLUG: self.board})
        report_dir = out / "reports" / ALPHA_SLUG
        page = (report_dir / "index.html").read_text()
        self.assertIn('<time datetime="2026-12-16">16 Dec 2026</time>', page)
        self.assertIn("Re-checked &lt;saved&gt; answers. No models were called again.", page)
        self.assertIn(f'href="{self.archive_rel}"', page)
        self.assertEqual((report_dir / self.archive_rel).read_bytes(), self.original)
        self.assertEqual(build.check_output(out, None), [])

    def test_revision_without_intact_previous_results_is_refused(self):
        for label, content in (("missing", None), ("fingerprint", self.original + b" ")):
            with self.subTest(label=label):
                if content is None:
                    self.archive.unlink()
                else:
                    self.archive.write_bytes(content)
                with self.assertRaisesRegex(build.BuildError, f"previous results.*{label}"):
                    self.build(reports=self.reports, overrides={ALPHA_SLUG: self.board})
                self.assertFalse((self.tmp / "dist").exists())

    def test_revision_cannot_display_unbound_scores(self):
        unbound = self.alpha_copy(release_lock_fingerprint="sha256:" + "1" * 64,
                                  scorer_provenance={**self.scorer, "release_lock_fingerprint": "sha256:" + "4" * 64})
        with self.assertRaisesRegex(build.BuildError, "results do not match the revision pins"):
            self.build(reports=self.reports, overrides={ALPHA_SLUG: unbound})
