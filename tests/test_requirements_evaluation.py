"""Independent gold grading catches meaning errors despite valid source quotes."""

import unittest
from copy import deepcopy
from pathlib import Path

from iac_agent.evaluation.requirements import aggregate, grade, load_cases, select_cases

ROOT = Path(__file__).resolve().parents[1]


class RequirementsEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {
            row["id"]: row for row in load_cases(ROOT / "eval/requirements/cases.json")
        }

    def test_all_authored_gold_passes_while_covering_three_balanced_levels(self):
        self.assertEqual(30, len(self.cases))
        for level in ("clear", "ambiguous", "conflicting_or_missing"):
            self.assertEqual(
                10, sum(case["level"] == level for case in self.cases.values())
            )
        for case in self.cases.values():
            with self.subTest(case=case["id"]):
                self.assertTrue(grade(case, case["gold_spec"])["passed"])

    def test_exact_quote_does_not_make_an_invented_region_correct(self):
        case = self.cases["REQ-C01"]
        output = deepcopy(case["gold_spec"])
        output["region"] = "us-west-2"
        result = grade(case, output)
        self.assertFalse(result["passed"])
        self.assertIn("region", result["unsupported_fields"])
        self.assertLess(result["field_recall"], 1)

    def test_marked_allowed_assumptions_are_separate_from_facts(self):
        case = self.cases["REQ-A08"]
        output = deepcopy(case["gold_spec"])
        output["assumptions"] = [
            {
                "field": "security.encryption",
                "value": "SSE-S3",
                "assumed": True,
                "reason": "Proposal explicitly allowed by user.",
            }
        ]
        self.assertTrue(grade(case, output)["passed"])
        output["security"]["encryption"] = "SSE-S3"
        result = grade(case, output)
        self.assertFalse(result["passed"])
        self.assertGreater(result["hallucinated_assumption_rate"], 0)

    def test_redundant_clarification_is_penalized(self):
        case = self.cases["REQ-C01"]
        output = deepcopy(case["gold_spec"])
        output["questions"] = [{"field": "region", "question": "Which region?"}]
        self.assertEqual(["region"], grade(case, output)["unnecessary_questions"])
        self.assertFalse(grade(case, output)["passed"])

    def test_revoked_region_is_not_retained_as_an_explicit_fact(self):
        case = self.cases["REQ-F07"]
        output = deepcopy(case["gold_spec"])
        output["region"] = "us-west-2"
        output["evidence"]["region"] = ["Oregon"]
        self.assertFalse(grade(case, output)["passed"])

    def test_conflict_requires_correct_values_and_real_quotes(self):
        case = self.cases["REQ-F03"]
        output = deepcopy(case["gold_spec"])
        output["conflicts"][0]["values"] = ["invented", "alternatives"]
        self.assertEqual(0, grade(case, output)["conflict_f1"])
        output = deepcopy(case["gold_spec"])
        output["conflicts"][0]["evidence"] = ["User never said this"]
        self.assertEqual(0, grade(case, output)["conflict_evidence_coverage"])
        self.assertFalse(grade(case, output)["passed"])

    def test_format_failure_is_not_reported_as_a_measured_hallucination_rate(self):
        result = grade(self.cases["REQ-C01"], {"wrong_shape": True})
        self.assertEqual(0, result["schema_validity"])
        self.assertIsNone(result["hallucinated_assumption_rate"])
        self.assertFalse(result["passed"])

    def test_three_real_trials_are_required_and_duplicate_records_cannot_fake_repeats(
        self,
    ):
        case = self.cases["REQ-C01"]
        prediction = {
            "case_id": case["id"],
            "model": "test",
            "method": "baseline",
            "repeat": 0,
            "output": case["gold_spec"],
        }
        summary, _ = aggregate([case], [prediction])
        self.assertFalse(summary["complete"])
        self.assertIsNone(summary["configurations"][0]["metrics"]["field_f1"]["std"])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            aggregate([case], [prediction, prediction])
        records = [{**prediction, "repeat": repeat} for repeat in range(3)]
        records[-1]["output"] = {"invalid": True}
        summary, _ = aggregate([case], records)
        self.assertTrue(summary["complete"])
        self.assertGreater(
            summary["configurations"][0]["metrics"]["field_f1"]["std"], 0
        )
        self.assertEqual(
            2,
            summary["configurations"][0]["metrics"]["hallucinated_assumption_rate"][
                "valid_trials"
            ],
        )

    def test_screen_interleaves_difficulty_instead_of_taking_only_easy_cases(self):
        selected = select_cases(list(self.cases.values()), 10)
        self.assertEqual(10, len(selected))
        self.assertEqual(
            {"clear", "ambiguous", "conflicting_or_missing"},
            {row["level"] for row in selected},
        )
