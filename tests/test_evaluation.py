from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from iac_agent.evaluation.__main__ import main
from iac_agent.evaluation.runner import evaluate, load_cases
from iac_agent.workflow import Workflow


CASES = Path(__file__).resolve().parents[1] / "eval" / "smoke.json"


class EvaluationTests(unittest.TestCase):
    def test_internal_smoke_suite_and_metric_denominators(self):
        report = evaluate(load_cases(CASES), Workflow())
        self.assertEqual((12, 12, 4, 3), (report["total"], report["behavior_passed"],
                                         report["successful_generations"], report["correct_refusals"]))
        self.assertFalse(report["deployability_measured"])

    def test_grader_does_not_trust_self_reported_success(self):
        workflow = Mock(provider="fake", validation="catalog")
        workflow.run.return_value = {"status": "SUCCEEDED", "report": {"checks": [{"status": "PASS"}]},
                                     "files": {"main.tf": 'resource "aws_s3_bucket" "app" {}'}}
        case = {"id": "independent-oracle", "task": "generate", "prompt": "create an instance",
                "expected": {"status": "SUCCEEDED", "resource_types": ["aws_instance"]}}
        report = evaluate([case], workflow)
        self.assertEqual(0, report["behavior_passed"])
        self.assertNotIn("aws_instance", workflow.run.call_args.args[0])
        self.assertEqual([], workflow.run.call_args.args[1])

    def test_grader_checks_provider_region_independently(self):
        workflow = Mock(provider="fake", validation="catalog")
        workflow.run.return_value = {
            "status": "SUCCEEDED",
            "files": {"main.tf": 'provider "aws" { region = "us-east-1" }\n'
                                  'resource "aws_s3_bucket" "app" {}'},
        }
        case = {"id": "region-oracle", "task": "generate", "prompt": "create an S3 bucket",
                "expected": {"status": "SUCCEEDED", "provider_region": "ap-southeast-1",
                             "resource_types": ["aws_s3_bucket"]}}

        report = evaluate([case], workflow)

        self.assertEqual(0, report["behavior_passed"])
        self.assertIn("Provider region mismatch: expected ap-southeast-1",
                      report["cases"][0]["failures"])

    def test_report_groups_labeled_cases_by_level_and_category(self):
        workflow = Mock(provider="fixture", validation="catalog")
        workflow.run.return_value = {"status": "FAILED", "error": {"code": "UNSUPPORTED_REQUIREMENT"}}
        cases = [
            {"id": "MAGI-000001", "case_code": "MAGI-000001", "level": "easy",
             "category": "unsupported", "task": "reject", "prompt": "reject me",
             "expected": {"status": "FAILED", "error_code": "UNSUPPORTED_REQUIREMENT"}},
            {"id": "MAGI-000002", "case_code": "MAGI-000002", "level": "hard",
             "category": "unsupported", "task": "reject", "prompt": "reject me too",
             "expected": {"status": "FAILED", "error_code": "UNSUPPORTED_REQUIREMENT"}},
        ]

        report = evaluate(cases, workflow)

        self.assertEqual({"total": 1, "passed": 1, "pass_rate": 1.0}, report["by_level"]["easy"])
        self.assertEqual({"total": 2, "passed": 2, "pass_rate": 1.0}, report["by_category"]["unsupported"])
        self.assertEqual("MAGI-000002", report["cases"][1]["case_code"])

    def test_cli_defaults_to_fixture_without_loading_live_settings(self):
        with patch("iac_agent.evaluation.__main__.configured_workflow") as configure, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(0, main(["--cases", str(CASES)]))
        configure.assert_not_called()
        self.assertEqual("fixture", json.loads(output.getvalue())["provider"])

    def test_cli_summary_only_saves_full_report_and_prints_aggregates(self):
        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "report.json"
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(0, main(["--cases", str(CASES), "--out", str(report_path),
                                          "--summary-only"]))
            printed = json.loads(output.getvalue())
            saved = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertNotIn("cases", printed)
        self.assertEqual(12, saved["total"])
        self.assertEqual(12, len(saved["cases"]))

    def test_duplicate_case_ids_are_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cases.json"
            case = {"id": "duplicate", "task": "generate", "prompt": "test", "expected": {}}
            path.write_text(json.dumps([case, case]), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_cases(path)
