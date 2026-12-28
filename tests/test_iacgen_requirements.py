"""Native IaCGen wording, explicit scoring scope and difficult semantic negatives."""

import csv
import hashlib
import json
import unittest
from copy import deepcopy
from pathlib import Path

from iac_agent.evaluation.requirements import grade, load_cases, select_cases

ROOT = Path(__file__).resolve().parents[1]


class IaCGenRequirementsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_cases(ROOT / "eval/requirements/iacgen-native-v1/cases.json")
        cls.lookup = {row["source_row_number"]: row for row in cls.cases}

    def test_thirty_unchanged_prompts_and_balanced_ten_case_screen(self):
        dataset = ROOT / "eval/requirements/iacgen-native-v1"
        source = dataset / "source.csv"
        manifest = json.loads((dataset / "manifest.json").read_text())
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), manifest["source_csv_sha256"])
        with source.open(encoding="utf-8", newline="") as stream:
            original = {int(row["row_number"]): row for row in csv.DictReader(stream)}
        self.assertEqual(30, len(self.cases))
        for row in self.cases:
            number = row["source_row_number"]
            self.assertEqual(f"iacgen-native-{number:03d}", row["id"])
            self.assertEqual(original[number]["prompt"].strip(), row["user_prompt"])
            self.assertIn("CloudFormation", row["user_prompt"])
            self.assertTrue(grade(row, row["gold_spec"])["passed"])
        screen = select_cases(self.cases, 10)
        self.assertEqual(
            {level: 2 for level in range(1, 6)},
            {
                level: sum(row["source_difficulty"] == level for row in screen)
                for level in range(1, 6)
            },
        )

    def test_billing_alarm_threshold_is_not_a_hard_budget(self):
        case = self.lookup[17]
        spec = deepcopy(case["gold_spec"])
        spec["budget"] = {"maximum_monthly_usd": 40, "hard_limit": True}
        self.assertIn(
            "budget.maximum_monthly_usd", grade(case, spec)["unsupported_fields"]
        )

    def test_db_subnet_group_across_azs_does_not_assert_rds_multi_az(self):
        case = self.lookup[34]
        spec = deepcopy(case["gold_spec"])
        spec["ha_dr"]["multi_az"] = True
        self.assertIn("ha_dr.multi_az", grade(case, spec)["unsupported_fields"])

    def test_eni_example_does_not_create_an_ec2_instance_count(self):
        case = self.lookup[14]
        spec = deepcopy(case["gold_spec"])
        spec["compute"]["count"] = 1
        self.assertIn("compute.count", grade(case, spec)["unsupported_fields"])

    def test_missing_upstream_annotations_are_not_scored_as_quality(self):
        case = self.lookup[0]
        result = grade(case, case["gold_spec"])
        self.assertIsNone(result["clarification_f1"])
        self.assertIsNone(result["conflict_f1"])
        self.assertIsNone(result["marked_assumption_precision"])
