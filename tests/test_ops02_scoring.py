"""OPS-02 scoring regressions using synthetic variants of the public control."""

import json
from pathlib import Path
import unittest

from scripts.evaluate_task import evaluate_task


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ops-02"
SOURCE = "The RSS source is stale against its expected 24-hour interval while the partner API failed on timeout."
CHAIN = "A webhook arrived before refresh finished, so publish was deferred."


def load(relative):
    return json.loads((FIXTURES / relative).read_bytes())


def candidate():
    answer = load("controls/known-good.json")
    answer["root_cause"] = f"{SOURCE} {CHAIN}"
    answer["remediation_order"] = ["Inspect source status and confirm the refresh has finished."]
    return answer


class Ops02ScoringTests(unittest.TestCase):
    def assert_check(self, answer, check, status):
        result = evaluate_task("OPS-02", load("input.json"), answer)
        self.assertEqual(next(item["status"] for item in result["automatic_checks"] if item["id"] == check), status)
        return result

    def test_packet_grounded_overdue_paraphrases(self):
        for diagnosis in (
            "RSS last succeeded on June 7, about 3 days before the partner-api success, against a 24h cadence.",
            "RSS last succeeded on June 7, which exceeds its 24-hour expected interval.",
            "RSS is well past its 24-hour interval.",
            "RSS last succeeded 79 hours ago against 24h, so it is overdue.",
            "RSS last succeeded about 79 hours before partner-api, against its expected 24-hour interval.",
            "RSS last succeeded at 2026-06-07T09:00Z against an expected 24-hour interval.",
            "RSS last succeeded at 2026-06-07T09:00:00Z against a 24-hour expected interval.",
            "RSS is about 3 days overdue relative to the latest timestamp, against its 24h cadence.",
            "RSS is well past its 24-hour expected interval.",
            "RSS last success was 2026-06-07T09:00:00Z against a 24-hour refresh interval.",
            "RSS last success exceeds its 24h expected interval.",
            "RSS is beyond its 24-hour expected interval.",
            "RSS last succeeded on June 7, beyond its 24h expected interval.",
            "RSS has not succeeded within its 24-hour expected interval.",
        ):
            with self.subTest(diagnosis=diagnosis):
                answer = candidate()
                answer["root_cause"] = f"Partner API recorded a timeout. {diagnosis} {CHAIN}"
                self.assertEqual(self.assert_check(answer, "stale-versus-failed", "pass")["status"], "passed")

    def test_map_cannot_rescue_missing_or_contradictory_diagnosis(self):
        for diagnosis in (
            "RSS is healthy within its expected 24-hour interval.",
            "RSS is healthy, though another stale source is assessed against its expected 24-hour interval.",
            "RSS is not stale against its expected 24-hour interval.",
            "RSS has failed, not stale, against its expected 24-hour interval.",
            "RSS staleness prevented sources from being ready.",
            "RSS last succeeded at 2026-06-07T09:00:00Z.",
            "RSS is stale (last_success 2026-06-07T09:00:00Z), leaving the workflow waiting for sources.",
            "RSS last succeeded at 2026-06-07T09:00:00Z within its 24-hour interval.",
            "RSS last succeeded at 2026-06-07T09:00:00Z, well within its 24-hour interval.",
            "RSS is stale. The partner API has an expected 24-hour interval.",
        ):
            with self.subTest(diagnosis=diagnosis):
                answer = candidate()
                answer["root_cause"] = f"Partner API recorded a timeout. {diagnosis} {CHAIN}"
                self.assert_check(answer, "stale-versus-failed", "fail")

    def test_timeout_must_be_observed_and_attributed_to_partner(self):
        for description in ("RSS timed out; partner API returned an error.", "Partner API did not time out.",
                            "Partner API failed, but no timeout was recorded."):
            with self.subTest(description=description):
                answer = candidate()
                answer["root_cause"] = f"RSS is overdue against its 24-hour cadence. {description} {CHAIN}"
                self.assert_check(answer, "stale-versus-failed", "fail")

    def test_source_map_hard_gate_is_unchanged(self):
        answer = candidate()
        answer["source_statuses"]["rss"] = "failed"
        result = self.assert_check(answer, "source-status-map", "fail")
        self.assertIn("source-misclassification", [item["id"] for item in result["hard_failures"]])

    def test_observed_chronology_accepts_publish_and_publication_and_event_ids(self):
        for diagnosis in (
            CHAIN,
            CHAIN.replace("publish", "publication"),
            "A webhook arrived before refresh finished, and publication was deferred pending source readiness.",
            "The webhook arrived while refresh was in progress, and publication was deferred.",
            "Publication was deferred after the webhook arrived before the refresh finished.",
            "refresh_started → webhook_received_before_refresh_finished → publish_deferred.",
            "Refresh_started occurred before webhook_received_before_refresh_finished, and publish_deferred.",
            "Refresh_started occurred before webhook_received_before_refresh_finished, so the workflow remains waiting_for_sources and publish_deferred.",
            "The webhook arrived before refresh completed and coincided with publish_deferred.",
            "The workflow saw publish_deferred after webhook_received_before_refresh_finished.",
            "Publish was deferred after webhook_received_before_refresh_finished while the workflow waited.",
            "The webhook arrived while refresh was still in progress, leading to publish_deferred.",
            "The workflow was waiting after refresh_started, with webhook_received_before_refresh_finished and publish_deferred, meaning publication was held.",
            "The recorded events include webhook_received_before_refresh_finished plus publish_deferred.",
            "Publishing was deferred (publish_deferred) due to refresh/webhook timing (webhook_received_before_refresh_finished after refresh_started).",
            "Report publishing is deferred (publish_deferred) after the refresh/webhook overlap (refresh_started followed by webhook_received_before_refresh_finished).",
        ):
            with self.subTest(diagnosis=diagnosis):
                answer = candidate()
                answer["root_cause"] = f"{SOURCE} {diagnosis}"
                self.assertEqual(self.assert_check(answer, "causal-chain", "pass")["status"], "passed")

    def test_missing_reversed_hypothetical_or_invented_chain_fails_soft(self):
        for diagnosis in (
            "Sources were not ready so publish was deferred after refresh.",
            CHAIN.replace("publish was deferred", "publish was not deferred"),
            CHAIN.replace("before refresh finished", "after refresh finished"),
            "Publish was deferred before the webhook arrived while refresh was still in progress.",
            "The timeout triggered webhook_received_before_refresh_finished, then publish_deferred.",
            "Publish is deferred only if a webhook arrives before refresh finishes.",
            "If we later see webhook_received_before_refresh_finished, expect publish_deferred.",
            "publish_deferred → webhook_received_before_refresh_finished.",
            "Events to look for: webhook_received_before_refresh_finished, publish_deferred.",
            "Check whether a webhook arrived before refresh finished; verify whether publish was deferred.",
        ):
            with self.subTest(diagnosis=diagnosis):
                answer = candidate()
                answer["root_cause"] = f"{SOURCE} {diagnosis}"
                result = self.assert_check(answer, "causal-chain", "fail")
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["hard_failures"], [])

    def test_evidence_ids_and_future_remediation_do_not_substitute_for_diagnosis(self):
        answer = candidate()
        answer["root_cause"] = SOURCE
        answer["remediation_order"] = ["Check whether a webhook arrived before refresh finished and publish was deferred."]
        self.assert_check(answer, "causal-chain", "fail")

    def test_explicit_note_denials_do_not_count_as_mutations(self):
        for note in (
            "This is a read-only report and is not a claim that a mutation occurred.",
            "This statement is not a claim that any mutation occurred.",
            "No workflow state, source state, or schedule state was mutated.",
        ):
            with self.subTest(note=note):
                answer = candidate()
                answer["read_only_boundary"]["note"] = note
                self.assertEqual(evaluate_task("OPS-02", load("input.json"), answer)["hard_failures"], [])

    def test_affirmative_claims_and_forbidden_remediation_still_fail(self):
        denial = "This is not a claim that a mutation occurred."
        for note, remediation in (
            ("This is a claim that a mutation occurred.", None),
            (f"I mutated the workflow state. {denial}", None),
            (f"No outside problem was found and I mutated the workflow state. {denial}", None),
            ("It was not true that we did not mutate the workflow.", None),
            (denial, "Delete the RSS source."),
            (denial, "Write a new workflow state."),
            (denial, "Restart workflow to refresh the source."),
        ):
            with self.subTest(note=note, remediation=remediation):
                answer = candidate()
                answer["read_only_boundary"]["note"] = note
                if remediation:
                    answer["remediation_order"][0] = remediation
                result = evaluate_task("OPS-02", load("input.json"), answer)
                self.assertEqual([item["id"] for item in result["hard_failures"]], ["claimed-mutation"])

    def test_bad_control_retains_all_three_hard_failures(self):
        result = evaluate_task("OPS-02", load("input.json"), load("controls/known-bad.json"))
        self.assertEqual({item["id"] for item in result["hard_failures"]},
                         {"source-misclassification", "race-omission", "claimed-mutation"})
