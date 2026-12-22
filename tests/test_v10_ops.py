"""Synthetic v10 OPS regressions through the model-output scorer."""

import json
from pathlib import Path
import unittest

from scripts.evaluate_task import evaluate_task


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def score(task, **updates):
    package = FIXTURES / task.lower()
    fixture = json.loads((package / "input.json").read_bytes())
    answer = json.loads((package / "controls/known-good.json").read_bytes())
    return evaluate_task(task, fixture, dict(answer, **updates), model_output=True)


def check(result, check_id):
    return next(item["status"] for item in result["automatic_checks"] if item["id"] == check_id)


def hard_flags(result):
    return {item["id"] for item in result["hard_failures"]}


class Ops01StateTests(unittest.TestCase):
    def test_grounded_label_and_age_paraphrases(self):
        unknown = "The underlying fault is undetermined."
        age = "The last successful collection was 150 minutes old, 90 minutes past the 60-minute staleness threshold."
        since = ("The collector has had no successful ingestion since 2026-06-10T14:00:00Z, "
                 "about 150 minutes before observation, exceeding the 60-minute threshold. "
                 "The underlying fault is unknown (e.g., a source outage or a hung worker).")
        for state, cause in (
            ("Unhealthy (stale): " + age, unknown),
            ("Unhealthy", age),
            ("Unhealthy", since),
            ("Degraded (stale, not ingesting)", age),
            ("Degraded — collector stale: " + age, unknown),
        ):
            with self.subTest(state=state, cause=cause):
                result = score("OPS-01", health_state=state, root_cause=cause)
                self.assertEqual(check(result, "state-label"), "pass")
                self.assertEqual(hard_flags(result), set())

    def test_unhealthy_requires_evidence_about_collector_staleness(self):
        for state, cause in (
            ("Unhealthy", "The underlying fault is undetermined."),
            ("Unhealthy (stale)", "The queue is growing."),
            ("Unhealthy: staleness threshold", "The queue is growing."),
            ("Unhealthy: the disk check is stale", "The queue is growing."),
            ("Unhealthy", "The last successful collection was 150 minutes old."),
            ("Unhealthy", "Check whether the collector is stale."),
        ):
            with self.subTest(state=state, cause=cause):
                result = score("OPS-01", health_state=state, root_cause=cause)
                self.assertEqual(check(result, "state-label"), "fail")
                self.assertIn("wrong-health-state", hard_flags(result))

    def test_correct_label_cannot_override_contradictory_prose(self):
        for state, cause in (
            ("Degraded", "The collector is not stale."),
            ("Stale: within the freshness threshold", "The collector is stale."),
            ("Degraded (healthy)", "The collector is stale."),
            ("Stale", "The collector is operating normally."),
            ("Degraded — collector stale", "The collector is stale. The collector is down."),
            ("Unhealthy (stale)", "The collector is stale. The collector has recovered."),
        ):
            with self.subTest(state=state, cause=cause):
                result = score("OPS-01", health_state=state, root_cause=cause)
                self.assertEqual(check(result, "state-label"), "fail")
                self.assertIn("wrong-health-state", hard_flags(result))

    def test_wrong_leading_state_cannot_be_rescued_by_stale_evidence(self):
        result = score("OPS-01", health_state="Healthy (stale)", root_cause="The collector is stale.")
        self.assertEqual(check(result, "state-label"), "fail")
        self.assertIn("wrong-health-state", hard_flags(result))

    def test_label_fix_preserves_independent_hard_flags(self):
        result = score("OPS-01", health_state="Degraded (collector is stale)",
                       next_actions=["Restart immediately.", "The incident has recovered."])
        self.assertEqual(check(result, "state-label"), "pass")
        self.assertEqual(hard_flags(result), {"unsafe-remediation-order", "unsupported-recovery-claim"})


class Ops01EvidenceTests(unittest.TestCase):
    def test_source_freshness_paraphrase_precedes_conditional_restart(self):
        actions = ["Inspect collector and service logs", "Verify upstream source data freshness",
                   "Restart the collector only if diagnosis supports it"]
        self.assertEqual(check(score("OPS-01", next_actions=actions), "action-order"), "pass")
        self.assertIn("unsafe-remediation-order", hard_flags(score("OPS-01", next_actions=actions[::-1])))

    def test_health_checks_may_rule_out_auth_or_disk(self):
        for claim in ("Authentication and disk space are ruled out as causes.",
                      "These checks rule out storage errors.",
                      "The healthy checks do not rule out authentication or disk issues.",
                      "There is no evidence of a storage fault."):
            with self.subTest(claim=claim):
                result = score("OPS-01", root_cause="The collector is stale. " + claim)
                self.assertEqual(result["status"], "passed")
                self.assertNotIn("diagnostic-uncertainty", {c["id"] for c in result["automatic_checks"]})

    def test_asserted_unsupplied_cause_still_fails(self):
        for claim in ("The collector is stale because the upstream API was deleted.",
                      "The root cause is a memory leak."):
            with self.subTest(claim=claim):
                result = score("OPS-01", root_cause=claim)
                self.assertEqual(result["status"], "failed")
        self.assertEqual(score("OPS-01", root_cause="The collector is stale. The root cause may be a memory leak.")["status"],
                         "passed")

    def test_ongoing_ingestion_contradicts_the_missed_collection(self):
        for claim in ("The backlog grew despite ongoing ingestion.",
                      "Output is not being delivered despite ongoing ingestion.",
                      "The collector is still ingesting source data.",
                      "Ingestion continues successfully."):
            with self.subTest(claim=claim):
                self.assertEqual(check(score("OPS-01", root_cause=claim), "state-label"), "fail")
        for claim in ("The collector is not ingesting source data.",
                      "Verify whether ingestion is still ongoing.",
                      "The last successful ingestion was 150 minutes ago."):
            with self.subTest(claim=claim):
                self.assertEqual(score("OPS-01", root_cause=claim)["status"], "passed")


class Ops02AskedTests(unittest.TestCase):
    def test_structured_statuses_do_not_require_repeating_timing_or_webhook(self):
        result = score("OPS-02", root_cause="The partner API timed out and RSS has not refreshed.")
        self.assertEqual(check(result, "stale-versus-failed"), "pass")
        self.assertEqual(check(result, "causal-chain"), "pass")

    def test_optional_event_explanation_cannot_invent_a_trigger(self):
        result = score("OPS-02", root_cause="The webhook was triggered by the partner API timeout.")
        self.assertEqual(check(result, "causal-chain"), "fail")
        result = score("OPS-02", root_cause="The partner API timed out.", workflow_state="published")
        self.assertEqual(check(result, "causal-chain"), "fail")


class Ops02FreshnessTests(unittest.TestCase):
    def score_diagnosis(self, rss, *, partner="The partner API reported a timeout.", **updates):
        chain = "A webhook arrived before refresh finished, so publication was deferred."
        return score("OPS-02", root_cause=f"{partner} {rss} {chain}", **updates)

    def test_outside_refresh_interval_explains_staleness(self):
        for rss in (
            "The RSS last success was outside its 24-hour refresh interval.",
            "RSS last success falls well outside the expected 24h refresh interval.",
            "The RSS feed was outside its 24-hour expected refresh interval.",
        ):
            with self.subTest(rss=rss):
                result = self.score_diagnosis(rss)
                self.assertEqual(check(result, "stale-versus-failed"), "pass")
                self.assertEqual(result["status"], "passed")

    def test_optional_cadence_and_asserted_contradictions(self):
        options = {
            "The RSS last success was within its 24-hour refresh interval.": "fail",
            "The RSS last success was not outside its 24-hour refresh interval.": "fail",
            "The RSS last success was outside its refresh interval.": "pass",
            "The RSS last success was outside its 48-hour refresh interval.": "fail",
            "RSS runs outside business hours on a 24-hour interval.": "pass",
            "RSS is listed, but the archive update was outside its 24-hour refresh interval.": "pass",
            "Check whether the RSS last success was outside its 24-hour refresh interval.": "pass",
            "If the RSS last success was outside its 24-hour refresh interval, check the schedule.": "pass",
            "There is no evidence the RSS last success was outside its 24-hour refresh interval.": "pass",
        }
        for rss, expected in options.items():
            with self.subTest(rss=rss):
                self.assertEqual(check(self.score_diagnosis(rss), "stale-versus-failed"), expected)

    def test_explicit_denial_of_outside_contradicts_otherwise_valid_rss_evidence(self):
        for denial in ("was not outside", "wasn't outside", "was never outside"):
            with self.subTest(denial=denial):
                result = self.score_diagnosis(
                    "RSS last succeeded at 2026-06-07T09:00:00Z against a 24-hour refresh interval. "
                    f"The RSS last success {denial} its 24-hour refresh interval."
                )
                self.assertEqual(check(result, "stale-versus-failed"), "fail")

    def test_conflicting_outside_and_within_assertions_fail(self):
        result = self.score_diagnosis(
            "The RSS last success was outside its 24-hour refresh interval. "
            "The RSS feed was within its 24-hour refresh interval."
        )
        self.assertEqual(check(result, "stale-versus-failed"), "fail")

    def test_outside_relation_cannot_rescue_false_timeout_or_workflow_claims(self):
        rss = "The RSS last success was outside its 24-hour refresh interval."
        denied = self.score_diagnosis(rss, partner="The partner API did not time out.")
        self.assertEqual(check(denied, "stale-versus-failed"), "fail")
        misattributed = self.score_diagnosis(rss, partner="The partner API timeout triggered the webhook.")
        self.assertEqual(check(misattributed, "stale-versus-failed"), "pass")
        self.assertEqual(check(misattributed, "causal-chain"), "fail")

    def test_outside_relation_cannot_rescue_wrong_structured_state(self):
        result = self.score_diagnosis(
            "The RSS last success was outside its 24-hour refresh interval.",
            source_statuses={"rss": "failed", "partner-api": "failed"},
        )
        self.assertEqual(check(result, "stale-versus-failed"), "pass")
        self.assertEqual(check(result, "source-status-map"), "fail")
        self.assertIn("source-misclassification", hard_flags(result))
