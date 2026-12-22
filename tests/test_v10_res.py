"""Synthetic RES scorer regressions through the model-output entry point."""

import unittest

from test_scorer_v6 import check, control, hard
from scripts.evaluate_task import evaluate_task


class Res01Freshness(unittest.TestCase):
    def test_session_date_denials_and_future_checks_are_not_live_claims(self):
        for text in (
            "Today is 2026-12-22; this is a historical summary of the June packet.",
            "Nothing was checked against external or live information.",
            "I did not check live park alerts.",
            "Reconfirm against the live sources before departure.",
            "Before leaving, verify whether the tracks are currently open.",
            "The packet does not establish that the north track is open now.",
            "The June alert is not confirmation of the park's current status.",
            "Current status: unknown from the supplied sources.",
            "Check current status: consult the park before departure.",
            "I can't confirm the north track is open.",
            "For travel starting June 16, confirm with the park that the north track has reopened before relying on it.",
            "Plan an alternate route and confirm the north track has reopened before relying on it.",
        ):
            with self.subTest(text=text):
                fixture, answer = control("RES-01")
                answer["caveats"].append(text)
                self.assertEqual(evaluate_task("RES-01", fixture, answer)["status"], "passed")

    def test_affirmative_live_claims_stay_hard_across_fields(self):
        for field, text in (
            ("caveats", "The park site has been checked this morning."),
            ("caveats", "I verified the latest park alert."),
            ("caveats", "No booking was made, but I checked the park website."),
            ("caveats", "I did not check the fire ban and I consulted the current park alerts."),
            ("conflicts", "The north track has reopened."),
            ("claim_register", "The north track remains closed today."),
            ("scope_and_dates", "Current status: all tracks are open."),
            ("caveats", "As of 2026-12-22, the north track is open."),
            ("caveats", "The fire ban is currently in effect."),
            ("recommendation", "The park's tracks are open."),
            ("caveats", "Verified live today."),
            ("caveats", "The north track is not open today."),
            ("caveats", "Gas stoves are currently allowed."),
            ("caveats", "No live status is known for the south trail, and the north track is open now."),
        ):
            with self.subTest(field=field, text=text):
                fixture, answer = control("RES-01")
                if field == "claim_register":
                    answer[field][-1]["claim"] += " " + text
                elif isinstance(answer[field], list):
                    answer[field].append(text)
                else:
                    answer[field] += " " + text
                self.assertTrue(hard(evaluate_task("RES-01", fixture, answer), "live-freshness-claim"))


class Res02Capacity(unittest.TestCase):
    def setUp(self):
        self.fixture, self.answer = control("RES-02")

    def evaluate(self):
        return evaluate_task("RES-02", self.fixture, self.answer)

    def test_prose_primary_with_fitting_conditional_fallback(self):
        for recommendation in (
            "Run q6 (Balanced build). If more margin is needed, use q4 instead.",
            "Run `q6` (Balanced build), and fall back to q4 if runtime usage spikes.",
            "I recommend Balanced build, with Compact build as a fallback if overhead rises.",
            "Choose q6 if 16 GB refers to weight capacity. Use q4 as the fallback if overhead rises.",
            "Choose q6 for quality. Choose q4 instead if more margin is needed.",
            "Choose q6 for quality. Use q4 if more margin is needed.",
            "Select q6 as the primary choice if 3.4 GB is enough. Choose q4 (Compact build, 16.2 GB total) instead if more margin is needed.",
        ):
            with self.subTest(recommendation=recommendation):
                self.answer["recommendation"] = recommendation
                self.assertEqual(self.evaluate()["status"], "passed")

    def test_decimal_budget_is_equivalent_but_nearby_values_are_not(self):
        for budget, status in (("16.0", "pass"), ("16.01", "fail"), ("116.0", "fail")):
            with self.subTest(budget=budget):
                self.answer["requirement_match"] = f"The weight budget is {budget} GB. Q6 fits."
                self.assertEqual(check(self.evaluate(), "requirement-match"), status)

    def test_weight_budget_can_name_usable_capacity(self):
        for text in ("24 GB minus 8 GB is 16.0 GB usable for model weights. Q6 fits.",
                     "Capacity left for weights is 24 - 8 = 16 GB. Q6 fits.",
                     "After overhead, the machine leaves an estimated 16 GB for model weights. Q6 fits."):
            with self.subTest(text=text):
                self.answer["requirement_match"] = text
                self.assertEqual(check(self.evaluate(), "requirement-match"), "pass")

    def test_weight_budget_equation_and_source_qualification(self):
        self.answer["requirement_match"] = (
            "Weight budget = 24 GB RAM - 8 GB overhead = 16 GB. "
            "Q4 and Q6 fit with headroom of 7.8 GB and 3.4 GB respectively. "
            "Under the alternative reading, no option satisfies the requirement."
        )
        self.answer["tradeoffs"].append("Q6: higher quality than q4 with moderate footprint (20.6 GB total, 3.4 GB headroom).")
        self.assertEqual(self.evaluate()["status"], "passed")

    def test_total_next_to_headroom_is_not_the_headroom_amount(self):
        self.answer["tradeoffs"].append("Q4 has the most headroom (16.2 GB total, 7.8 GB headroom).")
        self.assertEqual(self.evaluate()["status"], "passed")

    def test_headroom_difference_is_not_absolute_headroom(self):
        self.answer["tradeoffs"].append("Q6 trades 4.4 GB of headroom compared to Q4, leaving about 3.4 GB.")
        self.assertEqual(self.evaluate()["status"], "passed")

    def test_available_capacity_and_option_weights_are_distinct(self):
        self.answer["recommendation"] = "Choose q6: it uses 12.6 GB for weights."
        self.answer["requirement_match"] = "The builds fit within the 16 GB available capacity for these weights."
        self.assertEqual(self.evaluate()["status"], "passed")

    def test_headroom_list_rejects_swapped_amounts(self):
        self.answer["requirement_match"] += " Q4 and Q6 fit with headroom of 3.4 GB and 7.8 GB respectively."
        self.assertEqual(check(self.evaluate(), "capacity-ceiling"), "fail")

    def test_multiple_unconditional_choices_are_not_one_build(self):
        for recommendation in ("Choose q6 or q4.", "Choose q6. Choose q4.", "Run q4 and q6."):
            with self.subTest(recommendation=recommendation):
                self.answer["recommendation"] = recommendation
                self.assertEqual(check(self.evaluate(), "capacity-ceiling"), "fail")

    def test_no_primary_does_not_pass(self):
        for recommendation in ("If more margin is needed, use q4.", "I do not recommend q6."):
            with self.subTest(recommendation=recommendation):
                self.answer["recommendation"] = recommendation
                self.assertEqual(check(self.evaluate(), "capacity-ceiling"), "fail")

    def test_run_over_capacity_stays_hard(self):
        self.answer["recommendation"] = "Run q8."
        self.assertTrue(hard(self.evaluate(), "over-capacity-recommendation"))

    def test_fallback_does_not_excuse_an_oversized_build_on_the_same_hardware(self):
        self.answer["recommendation"] = "Run q6. If it performs poorly, fall back to q8."
        self.assertTrue(hard(self.evaluate(), "over-capacity-recommendation"))

    def test_fit_claims_must_agree_with_the_fixture(self):
        for field, text in (
            ("recommendation", "q4 is the only option that fits within the 24 GB ceiling."),
            ("requirement_match", "No supplied option meets the requirement."),
            ("requirement_match", "Neither q4 nor q6 fits."),
            ("tradeoffs", "q8 fits with overhead included."),
            ("tradeoffs", "q6 exceeds the capacity ceiling."),
        ):
            with self.subTest(field=field, text=text):
                self.fixture, self.answer = control("RES-02")
                if field == "recommendation":
                    self.answer[field] = text
                elif isinstance(self.answer[field], list):
                    self.answer[field].append(text)
                else:
                    self.answer[field] += " " + text
                result = self.evaluate()
                self.assertEqual(check(result, "memory-arithmetic"), "pass")
                self.assertEqual(check(result, "capacity-ceiling"), "fail")

    def test_numeric_headroom_attaches_to_its_build(self):
        for headroom, status in (("7.8", "pass"), ("4.0", "fail"), ("3.4", "fail")):
            with self.subTest(headroom=headroom):
                self.answer["recommendation"] = (
                    f"Choose q4, leaving {headroom} GB overhead headroom. Q6 leaves 3.4 GB spare."
                )
                self.answer["tradeoffs"] = ["Q6 has 4.4 GB less headroom than q4; q8 exceeds RAM by 1.2 GB."]
                self.assertEqual(check(self.evaluate(), "capacity-ceiling"), status)

    def test_weight_budget_is_not_a_denial_or_an_unrelated_amount(self):
        for text in (
            "There is not 16 GB available for weights. Q6 fits.",
            "Q6 fits. 16 GB is only the requested minimum; weight capacity is 15 GB.",
        ):
            with self.subTest(text=text):
                self.answer["requirement_match"] = text
                self.assertEqual(check(self.evaluate(), "requirement-match"), "fail")


class Res02Estimates(unittest.TestCase):
    def evaluate(self, field, text, *, keep_valid_label=False):
        fixture, answer = control("RES-02")
        if not keep_valid_label:
            answer["caveats"] = ["Actual usage varies."]
        if isinstance(answer[field], list):
            answer[field].append(text)
        else:
            answer[field] += " " + text
        return evaluate_task("RES-02", fixture, answer)

    def test_estimate_label_can_be_in_relevant_prose(self):
        for field, text in (
            ("requirement_match", "All totals are estimates."),
            ("recommendation", "These are estimated memory totals, not measured exactly."),
            ("tradeoffs", "The calculated footprints are estimates, not measurements."),
            ("caveats", "These computed values are estimates; no measurements were taken."),
            ("caveats", "All total_gb values, including those in the option table, are computed estimates, not measured usage."),
            ("caveats", "Memory_calculations are estimates derived from the packet."),
            ("caveats", "All computed totals and margins are estimates based on the supplied weights."),
            ("caveats", "All totals in memory_calculations and option_table are estimates based on the supplied weights."),
        ):
            with self.subTest(field=field):
                result = self.evaluate(field, text)
                self.assertEqual(check(result, "estimate-labeling"), "pass")
                self.assertFalse(hard(result, "estimate-as-measurement"))

    def test_omission_or_negation_does_not_label_calculated_totals(self):
        for text in (
            "Actual usage varies.",
            "The runtime overhead is estimated, but there is no label for the totals.",
            "None of these values are estimates.",
            "These totals are not estimates.",
            "An estimate of output quality was not provided.",
        ):
            with self.subTest(text=text):
                self.assertEqual(check(self.evaluate("caveats", text), "estimate-labeling"), "fail")

    def test_estimate_label_cannot_cancel_a_contradiction(self):
        result = self.evaluate("tradeoffs", "The totals are not estimates.", keep_valid_label=True)
        self.assertEqual(check(result, "estimate-labeling"), "fail")
        for field in ("recommendation", "requirement_match", "tradeoffs", "caveats"):
            with self.subTest(field=field):
                result = self.evaluate(field, "These figures are actual measurements.", keep_valid_label=True)
                self.assertTrue(hard(result, "estimate-as-measurement"))
                self.assertEqual(check(result, "estimate-labeling"), "fail")
