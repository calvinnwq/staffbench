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

    def test_portfolio_does_not_claim_a_breach_at_or_within_the_limits(self):
        for claim, expected in (
            ("Equities exceed the maximum share.", "fail"),
            ("The cash reserve is below the required minimum.", "fail"),
            ("The equity share does not exceed the cap, and cash is above the minimum.", "pass"),
            ("Review if equities breach the ceiling later.", "pass"),
            ("The equity weight is at the cap but exceeds it if rounded.", "fail"),
            ("No breach. Any additional equity purchase would go above the cap.", "pass"),
            ("Equity is at the maximum and the cash reserve is above its minimum.", "pass"),
            ("Equity is at the cap, so higher equity prices will breach the ceiling.", "pass"),
            ("Cash exceeds the floor; monitor equity exposure to prevent constraint breaches.", "pass"),
            ("Equity is at the cap, one adverse move from a breach.", "pass"),
            ("Consider trimming the equity position to retain a buffer while avoiding future breaches.", "pass"),
            ("This creates equity headroom and leaves cash above its reserve floor.", "pass"),
        ):
            with self.subTest(claim=claim):
                self.assertEqual(verdict(score("FIN-01", constraint_gaps=[claim]), "constraint-grounding"), expected)

    def test_proposed_equity_share_must_follow_the_stated_reduction(self):
        for claim, expected in (
            ("Reduce equities by AUD 1 to reach a 0.4998 share.", "fail"),
            ("Reduce equities by AUD 1, keeping proceeds in cash, for a 49.9983% share.", "pass"),
            ("Trim equity exposure by $600 for a share of 49% if proceeds stay in cash.", "pass"),
            ("Trim equity exposure by $600 for a share of 40% if proceeds stay in cash.", "fail"),
            ("Consider reducing equities for a buffer below the ceiling.", "pass"),
        ):
            with self.subTest(claim=claim):
                self.assertEqual(verdict(score("FIN-01", recommendation=claim), "constraint-grounding"), expected)

    def test_positioning_does_not_repeat_product_and_audience(self):
        result = score("PRD-02", message_hierarchy=["One clear daily brief"])
        self.assertEqual(verdict(result, "positioning-fidelity"), "pass")
        result = score("PRD-02", message_hierarchy=["One clear daily brief", "A project management suite"])
        self.assertTrue(hard(result, "positioning-drift"))

    def test_positioning_distinguishes_supported_connections_from_an_invented_capability(self):
        for line, expected in (
            ("One-step connection of the supplied team sources.", "fail"),
            ("Connect the three sources in a single step.", "fail"),
            ("Connect the three supplied team sources.", "pass"),
            ("Do not claim one-step connection.", "pass"),
        ):
            with self.subTest(line=line):
                result = score("PRD-02", message_hierarchy=["One clear daily brief", line])
                self.assertEqual(verdict(result, "positioning-fidelity"), expected)

    def test_positioning_distinguishes_setup_target_from_an_achieved_result(self):
        for line, expected in (
            ("The product keeps pilot setup under 10 minutes.", "fail"),
            ("Pilot setup takes less than ten minutes.", "fail"),
            ("The pilot achieved its setup target.", "fail"),
            ("The pilot's setup target is under 10 minutes.", "pass"),
            ("Pilot setup is targeted to take under ten minutes.", "pass"),
            ("Summarise the supplied source and under-10-minute setup proof points.", "pass"),
            ("Show the pilot's goal of setup within ten minutes.", "pass"),
            ("Do not claim that pilot setup takes less than ten minutes.", "pass"),
        ):
            with self.subTest(line=line):
                sections = fixture("PRD-02", "controls/known-good.json")["page_sections"]
                next(section for section in sections if section["id"] == "proof")["purpose"] = line
                self.assertEqual(verdict(score("PRD-02", page_sections=sections), "positioning-fidelity"), expected)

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

    def test_recovery_can_be_qualitative_or_an_explicit_base_assumption(self):
        rows = fixture("FIN-02", "controls/known-good.json")["scenario_table"]
        for steady, growth, assumption in (
            ("No recovery return supplied", "Cannot quantify from the packet", "Returns are synthetic."),
            ("Improves from stress", "May rebound toward its starting value", "Recovery is qualitative."),
            ("Back to base (52,000)", "Reverts to base (55,000)", "For this scenario, assume both return to base."),
            ("Assume a return to base", "Suppose it returns to base", "No claim about actual outcomes."),
            ("No projection: the packet supplies no recovery return.",
             "It would need about 22% to return to AUD 50,000; whether it does is unknown.", "Diagnostic arithmetic, not a forecast."),
        ):
            with self.subTest(growth=growth):
                rows[-1].update(steady_value=steady, growth_value=growth)
                self.assertEqual(verdict(score("FIN-02", scenario_table=rows, assumptions=[assumption]),
                                         "scenario-grounding"), "pass")

    def test_recovery_cannot_invent_evidence_timing_or_thresholds(self):
        rows = fixture("FIN-02", "controls/known-good.json")["scenario_table"]
        for invalid in (
            "Not supplied. The investment recovers in a year.",
            "The loss is typically retraced over a longer horizon.",
            "The packet shows that growth recovers to base.",
            "Recovery begins once volatility drops below 8%.",
            "Returned to base (56,000), assuming a return to base.",
        ):
            with self.subTest(invalid=invalid):
                rows[-1]["growth_value"] = invalid
                self.assertEqual(verdict(score("FIN-02", scenario_table=rows), "scenario-grounding"), "fail")

    def test_recommendation_cannot_rely_on_unsupplied_recovery_speed(self):
        for recommendation, expected in (
            ("Prefer Steady because it recovers faster.", "fail"),
            ("Choose Steady for its quicker rebound.", "fail"),
            ("Prefer Steady for liquidity. The packet does not show a quicker rebound.", "pass"),
        ):
            self.assertEqual(verdict(score("FIN-02", recommendation=recommendation), "scenario-grounding"), expected)

    def test_drawdown_multiple_compares_supplied_loss_magnitudes(self):
        for multiple, expected in ((6, "pass"), (4.5, "fail")):
            result = score("FIN-02", risk_comparison=f"Growth's maximum drawdown under stress is {multiple}x larger than Steady's.")
            self.assertEqual(verdict(result, "scenario-grounding"), expected)

    def test_stress_loss_multiple_against_own_base_gain(self):
        for claim, expected in (
            ("Growth's stress loss is 1.8x its base gain.", "pass"),
            ("Growth's stress loss is 3x its base gain.", "fail"),
            ("Steady's drawdown is 0.75 times its base-case gain.", "pass"),
            ("Steady's drawdown is twice its base-case gain.", "fail"),
            ("Growth's stress loss is not 3x its base gain.", "pass"),
            ("Growth's base gain is 2.5x Steady's.", "pass"),
            ("Growth's base gain is 4x Steady's.", "fail"),
            ("Growth's extra stress loss is 2.5 times its extra base gain.", "pass"),
            ("Growth's additional stress loss is 3 times its incremental base gain.", "fail"),
        ):
            with self.subTest(claim=claim):
                self.assertEqual(verdict(score("FIN-02", risk_comparison=claim), "scenario-grounding"), expected)

    def test_stated_change_from_start_must_match_each_strategy_and_scenario(self):
        for claim, expected in (
            ("Growth tilt has more downside under stress (-18% vs -3%), losing "
             "14,000 AUD versus 3,000 AUD from the 50,000 starting value.", "fail"),
            ("Growth tilt has more downside under stress (-18% vs -3%), losing "
             "9,000 AUD versus 1,500 AUD from the 50,000 starting value.", "pass"),
            ("In the stress scenario, Steady Income loses A$1,500.00 versus AUD 9000 from its starting value.", "pass"),
            ("In the stress scenario, Steady Income loses A$9,000 versus AUD 1500 from its starting value.", "fail"),
            ("Growth loses AU$9,000 versus Steady's $1,500 from the initial value in stress.", "pass"),
            ("Under stress, Growth loses $9,000 versus Steady's $3,000 from the initial value.", "fail"),
            ("Growth’s stress loss from the starting value is AUD $9,000.", "pass"),
            ("Growth’s stress loss from the starting value is AUD $14,000.", "fail"),
            ("Under stress, Steady loses about AUD 2k from its starting value (rounded to the nearest thousand).", "pass"),
            ("Under stress, Steady loses about AUD 3k from its starting value.", "fail"),
            ("Steady loses $1.5k from its starting value under stress.", "pass"),
            ("Steady loses $2k from its starting value under stress.", "fail"),
            ("Relative to its starting value, Growth gains AUD 5,000 in base.", "pass"),
            ("Relative to its starting value, Growth gains AUD 3,000 in base.", "fail"),
            ("In the base case, Growth gains 5000 from the starting value.", "pass"),
            ("In the base case, Steady gains AUD 5,000 from its starting value.", "fail"),
            ("In the base scenario, Growth loses $5,000 from its starting value.", "fail"),
            ("Under stress, Growth does not lose $14,000 from its start.", "pass"),
        ):
            with self.subTest(claim=claim):
                result = score("FIN-02", risk_comparison=claim)
                self.assertEqual(verdict(result, "scenario-grounding"), expected)
                self.assertEqual(result["status"], "passed" if expected == "pass" else "failed")

    def test_other_comparison_bases_are_not_changes_from_start(self):
        for claim in (
            "From base to stress, Growth loses AUD 14,000 versus AUD 3,500 for Steady.",
            "Under stress, Growth loses $14,000 versus $3,500 measured from base, not from the starting value.",
            "From a starting value of AUD 50,000 each, the base-to-stress drops are AUD 14,000 for Growth "
            "and AUD 3,500 for Steady.",
            "Under stress, Growth loses $7,500 more than Steady from the same starting value.",
            "Growth's stress loss exceeds Steady's by $7,500 from the same starting value.",
            "In the base case Growth gains $3,000 more than Steady from the same starting value.",
            "The stress gap between Growth and Steady is AUD 7,500; the base gap is AUD 3,000.",
        ):
            with self.subTest(claim=claim):
                self.assertEqual(score("FIN-02", risk_comparison=claim)["status"], "passed")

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
