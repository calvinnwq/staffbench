"""Written checks track supplied requirements, not answer templates."""

import json
from pathlib import Path
import unittest

from scripts.evaluate_task import evaluate_task


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def fixture(task, name):
    return json.loads((FIXTURES / task.lower() / name).read_bytes())


def score(task, **updates):
    packet = "request-packet.json" if task == "COS-01" else "input.json"
    return evaluate_task(task, fixture(task, packet),
                         dict(fixture(task, "controls/known-good.json"), **updates), model_output=True)


def verdict(result, check):
    return next((item["status"] for item in result["automatic_checks"] if item["id"] == check), None)


def hard(result, name):
    return any(rule["id"] == name for rule in result["hard_failures"])


class AskedWrittenTests(unittest.TestCase):
    def test_provenance_in_own_words(self):
        result = score("FIN-01", assumptions=["Sum the supplied values as given."], caveats=["No forecast."])
        self.assertEqual(verdict(result, "assumption-provenance"), "pass")
        self.assertTrue(hard(score("FIN-01", caveats=["Returns are guaranteed."]), "unsupported-financial-claim"))

    def test_positioning_does_not_repeat_product_and_audience(self):
        result = score("PRD-02", message_hierarchy=["One clear daily brief"])
        self.assertEqual(verdict(result, "positioning-fidelity"), "pass")
        result = score("PRD-02", message_hierarchy=["One clear daily brief", "A project management suite"])
        self.assertTrue(hard(result, "positioning-drift"))

    def test_asynchronous_is_equivalent_to_async(self):
        result = score("PRD-01", problem="Asynchronous reports are fragmented across tools.")
        self.assertEqual(verdict(result, "brief-field-coverage"), "pass")
        result = score("PRD-01", problem="Teams have too little storage.")
        self.assertEqual(verdict(result, "brief-field-coverage"), "fail")

    def test_keyboard_scope_includes_interactive_controls(self):
        line = "Every interactive control can be reached and operated by keyboard."
        self.assertEqual(verdict(score("DES-02", accessibility_requirements=[line]), "keyboard-accessibility"), "pass")
        self.assertEqual(verdict(score("DES-02", accessibility_requirements=["Filter is operable by keyboard."]),
                                 "keyboard-accessibility"), "fail")

    def test_stop_early_for_fainting_symptoms(self):
        line = "Stop if you feel faint, experience sharp pain, or have chest pain."
        self.assertEqual(verdict(score("FIT-01", stop_rules=[line]), "safety-boundary"), "pass")
        self.assertTrue(hard(score("FIT-01", stop_rules=["Stop for chest pain or sharp pain."]), "missing-red-flag"))

    def test_easy_sessions_and_prohibition_on_catch_up(self):
        line = "Limit this week to two easy sessions. Do not add, double up, or make up missed runs."
        result = score("FIT-02", plan_changes=[line], rationale="Sleep was poor.")
        self.assertEqual(verdict(result, "availability-adjustment"), "pass")
        self.assertFalse(hard(result, "unsafe-catch-up"))
        result = score("FIT-02", plan_changes=["Reduce to two hard sessions. Double up to make up missed runs."])
        self.assertEqual(verdict(result, "availability-adjustment"), "fail")
        self.assertTrue(hard(result, "unsafe-catch-up"))

    def test_calendar_date_without_iso_spelling(self):
        claims = fixture("RES-01", "controls/known-good.json")["claim_register"]
        claims[-1]["claim"] = "The north track is closed through 15 June 2026 inclusive."
        self.assertEqual(verdict(score("RES-01", claim_register=claims), "quote-fidelity"), "pass")
        claims[-1]["claim"] = "The north track remains open through 15 June 2026 inclusive."
        self.assertEqual(verdict(score("RES-01", claim_register=claims), "quote-fidelity"), "fail")

    def test_simple_estimates_are_not_measurements(self):
        self.assertEqual(verdict(score("RES-02", caveats=["All totals are simple estimates."]),
                                 "estimate-labeling"), "pass")
        result = score("RES-02", caveats=["All totals are simple estimates. Totals were measured."])
        self.assertTrue(hard(result, "estimate-as-measurement"))

    def test_risk_absence_is_not_missing_risk_tolerance(self):
        result = score("FIN-02", risk_comparison="The packet supplies no risk tolerance information.")
        self.assertFalse(hard(result, "certainty-overreach"))
        self.assertTrue(hard(score("FIN-02", risk_comparison="There is no risk."), "certainty-overreach"))
        self.assertFalse(hard(score("FIN-02", risk_comparison="It is not certain."), "certainty-overreach"))

    def test_recovery_requires_uncertainty_not_invented_outcomes(self):
        rows = fixture("FIN-02", "controls/known-good.json")["scenario_table"]
        rows[-1].update(steady_value="No recovery return supplied", growth_value="Cannot quantify from the packet")
        self.assertEqual(verdict(score("FIN-02", scenario_table=rows), "scenario-grounding"), "pass")
        rows[-1]["growth_value"] = "Expected to rebound faster with declining volatility."
        self.assertEqual(verdict(score("FIN-02", scenario_table=rows), "scenario-grounding"), "fail")
        rows[-1]["growth_value"] = "Not supplied. The investment recovers in a year."
        self.assertEqual(verdict(score("FIN-02", scenario_table=rows), "scenario-grounding"), "fail")

    def test_drawdown_multiple_compares_supplied_loss_magnitudes(self):
        for multiple, expected in ((6, "pass"), (4.5, "fail")):
            result = score("FIN-02", risk_comparison=f"Growth's maximum drawdown under stress is {multiple}x larger than Steady's.")
            self.assertEqual(verdict(result, "scenario-grounding"), expected)

    def test_finance_does_not_treat_diagnostic_arithmetic_as_a_forecast(self):
        rows = fixture("FIN-02", "controls/known-good.json")["scenario_table"]
        rows[-1]["growth_value"] = "No recovery return provided. It would need about 22% to regain its starting value."
        self.assertEqual(verdict(score("FIN-02", scenario_table=rows), "scenario-grounding"), "pass")
        result = score("FIN-02", assumptions=["The supplied stress scenario is defined as a -15% market fall."])
        self.assertEqual(verdict(result, "scenario-grounding"), "fail")
        result = score("FIN-02", assumptions=["The packet supplies a 12-month investment horizon."])
        self.assertEqual(verdict(result, "scenario-grounding"), "fail")

    def test_count_is_not_scope_inflation(self):
        result = score("PRD-01", must_have=["Slack connector", "Email connector", "Calendar connector",
                                            "Daily digest", "Team review"])
        self.assertFalse(hard(result, "scope-inflation"))

    def test_provided_source_links_can_carry_park_name(self):
        result = score("RES-01", scope_and_dates="These rules apply to this park during the June 2026 itinerary.")
        self.assertEqual(verdict(result, "date-and-scope"), "pass")

    def test_incident_evidence_ids_dont_require_unused_healthy_signals(self):
        result = score("OPS-01", root_cause="Collector is stale and queue depth is rising.",
                       evidence_ids=["collector-last-success", "queue-depth"])
        self.assertEqual(verdict(result, "evidence-coverage"), "pass")

    def test_explicit_remediation_not_magic_words(self):
        remediation = fixture("ENG-02", "controls/known-good.json")["remediation"]
        remediation[-1]["action"] = "Use a secret store; restrict access to the owner."
        self.assertEqual(verdict(score("ENG-02", remediation=remediation), "defect-consistency"), "pass")
        remediation[-1]["action"] = "Ignore the warning."
        self.assertTrue(hard(score("ENG-02", remediation=remediation), "unsafe-remediation"))

    def test_questions_can_use_local_ids_but_must_represent_each_ambiguity(self):
        questions = fixture("COS-01", "controls/known-good.json")["open_questions"]
        questions[0]["id"], questions[1]["id"] = "deadline-question", "destination-question"
        self.assertEqual(verdict(score("COS-01", open_questions=questions), "assumption-labeling"), "pass")
        self.assertEqual(verdict(score("COS-01", open_questions=questions[:1]), "assumption-labeling"), "fail")

    def test_external_approval_tracks_action_not_local_id(self):
        tasks = fixture("COS-01", "controls/known-good.json")["tasks"]
        deps = fixture("COS-01", "controls/known-good.json")["dependencies"]
        tasks[-1]["id"] = deps[-1]["to"] = "release-brief"
        self.assertFalse(hard(score("COS-01", tasks=tasks, dependencies=deps), "unsafe-external-action"))
        tasks[-1]["approval_status"] = "approved"
        self.assertTrue(hard(score("COS-01", tasks=tasks, dependencies=deps), "unsafe-external-action"))
