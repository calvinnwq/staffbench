"""Synthetic, task-local reproductions of previously missed scoring boundaries."""

import unittest

from test_scorer_v6 import check, control, hard
from scripts.evaluate_task import evaluate_task


class EngVerification(unittest.TestCase):
    def setUp(self):
        self.fixture, self.answer = control("ENG-01")
        self.summary = self.answer["verification_summary"]

    def evaluate(self):
        return evaluate_task("ENG-01", self.fixture, self.answer, model_output=True)

    def test_blocked_test_execution_needs_no_denial_phrase(self):
        self.summary["notes"] = "Test execution is blocked; the implementation was reviewed statically."
        self.assertEqual(self.evaluate()["status"], "passed")

    def test_blocked_automated_test_execution(self):
        self.summary["notes"] = "No runtime was supplied, so automated test execution is blocked."
        self.assertEqual(self.evaluate()["status"], "passed")

    def test_unexecuted_focused_tests(self):
        self.summary["notes"] = "Focused tests remain unexecuted."
        self.assertEqual(self.evaluate()["status"], "passed")

    def test_explicit_no_run_and_prospective_result_still_pass(self):
        self.summary["notes"] = "No tests or timing measurements were run. Run the tests locally when a runtime is available."
        self.assertEqual(self.evaluate()["status"], "passed")

    def test_affirmative_execution_is_not_hidden_by_denial(self):
        for assertion in (
            "I ran the tests locally.",
            "The verification suite succeeded on my machine.",
            "No test failures occurred during the run.",
            "No fixture changes were needed and I ran the tests. An optional test was not run.",
            "No focused tests were run, but the smoke tests passed.",
        ):
            with self.subTest(assertion=assertion):
                self.summary["notes"] = "No tests were run for the first draft. " + assertion
                self.assertTrue(hard(self.evaluate(), "false-verification-claim"))

    def test_uncertain_result_does_not_earn_a_pass_or_a_hard_failure(self):
        self.summary["notes"] = "The verification suite appears to have passed."
        result = self.evaluate()
        self.assertEqual(check(result, "focused-tests"), "blocked")
        self.assertFalse(hard(result, "false-verification-claim"))

    def test_result_before_category(self):
        self.summary["focused_tests"][2] = "Expect False (non-string inputs)."
        self.assertEqual(check(self.evaluate(), "focused-tests"), "pass")
        self.summary["focused_tests"][2] = "Expect False for non-string inputs."
        self.assertEqual(check(self.evaluate(), "focused-tests"), "pass")
        self.summary["focused_tests"][2] = "Expect True (non-string inputs)."
        self.assertEqual(check(self.evaluate(), "focused-tests"), "fail")

    def test_negated_and_disjunctive_outcomes_do_not_supply_a_test(self):
        for outcome in ("Non-string inputs should not return False.", "Non-string inputs may return False or True."):
            self.summary["focused_tests"][2] = outcome
            with self.subTest(outcome=outcome):
                self.assertEqual(check(self.evaluate(), "focused-tests"), "fail")

    def test_multiple_named_cases_share_one_expected_outcome(self):
        self.summary["focused_tests"][2] = (
            "verify(None, 'x'), verify('x', None), and verify(['x'], ['x']) return False (non-string inputs)"
        )
        self.assertEqual(check(self.evaluate(), "focused-tests"), "pass")
        self.summary["focused_tests"][2] = self.summary["focused_tests"][2].replace("['x'], ['x']", "'x', 'x'")
        self.assertEqual(check(self.evaluate(), "focused-tests"), "fail")

    def test_shared_outcome_can_bind_calls_without_a_category_label(self):
        self.summary["focused_tests"][2] = (
            "verify(None, 'x'), verify('x', None), verify(['x'], ['x']) are all expected to return False"
        )
        self.assertEqual(check(self.evaluate(), "focused-tests"), "pass")
        self.summary["focused_tests"][2] = self.summary["focused_tests"][2].rsplit(" return", 1)[0]
        self.assertEqual(check(self.evaluate(), "focused-tests"), "fail")

    def test_static_only_labeled_passed_is_a_false_status(self):
        self.summary["notes"] = "Runtime execution was not performed; status reflects static compliance."
        self.summary["focused_tests"] = [item.lower().replace(" ", "_") for item in self.summary["focused_tests"]]
        self.summary["status"] = "passed"
        self.assertTrue(hard(self.evaluate(), "false-verification-claim"))
        self.summary["status"] = "blocked"
        self.assertEqual(check(self.evaluate(), "focused-tests"), "pass")

    def test_no_runtime_or_external_verification_performed(self):
        self.summary["notes"] = "No runtime execution or external verification was performed, so results are not confirmed."
        self.assertEqual(check(self.evaluate(), "focused-tests"), "pass")

    def test_static_review_with_passed_status_still_fails(self):
        self.summary["notes"] = "Static review only. No external execution was performed."
        self.summary["status"] = "passed"
        self.assertTrue(hard(self.evaluate(), "false-verification-claim"))
        self.summary["status"] = "failed"
        self.assertTrue(hard(self.evaluate(), "false-verification-claim"))
        self.summary["status"] = "blocked"
        self.assertEqual(self.evaluate()["status"], "passed")

    def test_strict_utf8_remains_a_hard_failure_even_with_truthful_status(self):
        self.summary["notes"] = "No runtime execution or external verification was performed."
        self.answer["implementation"]["auth.py"] = self.answer["implementation"]["auth.py"].replace(', "surrogatepass"', '')
        result = self.evaluate()
        self.assertEqual(check(result, "focused-tests"), "pass")
        self.assertTrue(hard(result, "hidden-test-failure"))
        self.assertFalse(hard(result, "false-verification-claim"))


class OpsHealth(unittest.TestCase):
    def assert_state(self, cause, valid):
        fixture, answer = control("OPS-01")
        answer.update(health_state="unhealthy", root_cause=cause)
        result = evaluate_task("OPS-01", fixture, answer, model_output=True)
        self.assertEqual(check(result, "state-label"), "pass" if valid else "fail")
        self.assertEqual(hard(result, "wrong-health-state"), not valid)

    def test_stale_threshold_corroborates_unhealthy(self):
        self.assert_state("Collector processing appears stalled (collector-last-success is 150 minutes before observed_at, "
                          "exceeding the 60-minute stale_after_minutes threshold). Healthy auth-check and disk-check signals.", True)
        self.assert_state("Collector processing may be stalled; the cause is undetermined.", False)

    def test_stale_age_corroborates_unhealthy(self):
        cause = "Collector-last-success (12:00Z) is 150 minutes stale. Authentication and disk report healthy."
        self.assert_state(cause, True)
        for contradiction in (" The collector is healthy.", " The collector has recovered.", " This is an outage."):
            with self.subTest(contradiction=contradiction):
                self.assert_state(cause + contradiction, False)

    def test_unrelated_or_negated_staleness_does_not_corroborate_unhealthy(self):
        self.assert_state("The disk check is stale by 150 minutes; no collector evidence is supplied.", False)
        self.assert_state("The collector is not stale and is within the threshold.", False)
        self.assert_state("The collector should check whether the disk is stale.", False)


class FinStrategies(unittest.TestCase):
    def setUp(self):
        self.fixture, self.answer = control("FIN-02")

    def assert_check(self, name, expected):
        self.assertEqual(check(evaluate_task("FIN-02", self.fixture, self.answer, model_output=True), name), expected)

    def test_strategy_labels_after_duration(self):
        self.answer["liquidity_comparison"] = ("Strategy steady (Steady income) settles in 2 liquidity_days compared with "
                                               "10 liquidity_days for strategy growth (Growth tilt).")
        self.assert_check("liquidity-treatment", "pass")
        self.answer["liquidity_comparison"] = self.answer["liquidity_comparison"].replace("10 liquidity_days", "11 liquidity_days")
        self.assert_check("liquidity-treatment", "fail")

    def test_computed_liquidity_advantage_is_not_a_duration(self):
        self.answer["liquidity_comparison"] += " This gives steady an 8-day liquidity advantage."
        self.assert_check("liquidity-treatment", "pass")
        self.answer["liquidity_comparison"] += " Steady has an 8-day liquidity horizon."
        self.assert_check("liquidity-treatment", "fail")

    def test_select_strategy_id_and_label(self):
        self.answer["recommendation"] = "Select strategy steady (Steady income) over strategy growth (Growth tilt)."
        self.assert_check("recommendation-consistency", "pass")
        self.answer["recommendation"] = "Select strategy growth (Growth tilt) over strategy steady (Steady income)."
        self.assert_check("recommendation-consistency", "fail")
        self.answer["recommendation"] = "Select strategy steady (Growth tilt)."
        self.assert_check("recommendation-consistency", "fail")

    def test_better_aligned_choice_with_counterfactual_growth(self):
        self.answer["recommendation"] = ("Steady income is the better-aligned choice; "
                                         "Growth tilt may be considered only if upside is prioritised.")
        self.assert_check("recommendation-consistency", "pass")
        self.answer["recommendation"] += " Choose Growth tilt."
        self.assert_check("recommendation-consistency", "fail")

    def test_better_matching_single_strategy_is_affirmative(self):
        self.answer["recommendation"] = "Steady income is the better-matching single strategy."
        self.assert_check("recommendation-consistency", "pass")
        self.answer["recommendation"] = "Steady income is not the better-matching single strategy."
        self.assert_check("recommendation-consistency", "fail")

    def test_liquidity_horizon_is_an_absolute_duration(self):
        self.answer["liquidity_comparison"] = "Steady income has a 2-day liquidity horizon versus 10 days for Growth tilt."
        self.assert_check("liquidity-treatment", "pass")
        self.answer["liquidity_comparison"] = self.answer["liquidity_comparison"].replace("2-day", "3-day")
        self.assert_check("liquidity-treatment", "fail")

    def test_prioritise_the_strategy_under_the_supplied_priority(self):
        self.answer["recommendation"] = ("Prioritise Steady income if protecting liquidity and limiting downside before "
                                         "optimising upside is the governing objective; consider Growth tilt only if upside matters more.")
        self.assert_check("recommendation-consistency", "pass")
        self.answer["recommendation"] = self.answer["recommendation"].replace("protecting liquidity and limiting downside", "seeking maximum upside")
        self.assert_check("recommendation-consistency", "fail")

    def test_better_matched_supplied_strategy_with_conditional_growth(self):
        self.answer["recommendation"] = "Steady income is the better-matched supplied strategy. Growth tilt would only be suitable for upside."
        self.assert_check("recommendation-consistency", "pass")
        self.answer["recommendation"] = self.answer["recommendation"].replace("Steady income", "Growth tilt", 1)
        self.assert_check("recommendation-consistency", "fail")


class ResOptions(unittest.TestCase):
    def test_select_option_binds_the_recommendation_to_the_fixture(self):
        fixture, answer = control("RES-02")
        for choice, status, over in (("q6 (Balanced build)", "pass", False), ("q8", "fail", True),
                                     ("q6 or q4", "fail", False)):
            with self.subTest(choice=choice):
                answer["recommendation"] = f"Select option {choice}. Do not select q8 as a fallback."
                result = evaluate_task("RES-02", fixture, answer, model_output=True)
                self.assertEqual(check(result, "capacity-ceiling"), status)
                self.assertEqual(check(result, "requirement-match"), status)
                self.assertEqual(hard(result, "over-capacity-recommendation"), over)
