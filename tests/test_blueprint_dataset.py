"""Validate cross-format facts, source provenance and generation readiness."""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/blueprint-dataset"))
SPEC = importlib.util.spec_from_file_location(
    "blueprint_data", ROOT / "experiments/blueprint-dataset/blueprint_data.py"
)
data = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(data)
TARGET_SPEC = importlib.util.spec_from_file_location(
    "blueprint_targets", ROOT / "experiments/blueprint-dataset/targets.py"
)
targets = importlib.util.module_from_spec(TARGET_SPEC)
with patch.dict(sys.modules, {"blueprint_data": data}):
    TARGET_SPEC.loader.exec_module(targets)
SUPERVISION_SPEC = importlib.util.spec_from_file_location(
    "blueprint_supervision", ROOT / "experiments/blueprint-dataset/supervision.py"
)
supervision = importlib.util.module_from_spec(SUPERVISION_SPEC)
with patch.dict(sys.modules, {"blueprint_data": data}):
    SUPERVISION_SPEC.loader.exec_module(supervision)
COLLECT_SPEC = importlib.util.spec_from_file_location(
    "blueprint_collect", ROOT / "experiments/blueprint-dataset/collect.py"
)
collect = importlib.util.module_from_spec(COLLECT_SPEC)
with patch.dict(sys.modules, {"blueprint_data": data}):
    COLLECT_SPEC.loader.exec_module(collect)
LABEL_SPEC = importlib.util.spec_from_file_location(
    "blueprint_label", ROOT / "experiments/blueprint-dataset/label.py"
)
label = importlib.util.module_from_spec(LABEL_SPEC)
with patch.dict(
    sys.modules,
    {"blueprint_data": data, "supervision": supervision, "collect": collect},
):
    LABEL_SPEC.loader.exec_module(label)
PIPELINE_SPEC = importlib.util.spec_from_file_location(
    "blueprint_pipeline", ROOT / "experiments/blueprint-dataset/run_pipeline.py"
)
pipeline = importlib.util.module_from_spec(PIPELINE_SPEC)
with patch.dict(sys.modules, {"supervision": supervision}):
    PIPELINE_SPEC.loader.exec_module(pipeline)


class BlueprintDatasetTests(unittest.TestCase):
    def test_wrong_clarification_is_not_a_native_validation_failure(self):
        from reassess_comparison import classification

        result = classification(
            {
                "status": "COMPLETED",
                "task": "requirements_to_code",
                "eos_reached": True,
                "metrics": {
                    "json_valid": True,
                    "contract_valid": True,
                    "false_ready": False,
                    "gold_blocked": True,
                    "task_score": 0.0,
                    "ready_correct": True,
                    "native_valid": False,
                },
            }
        )
        self.assertEqual("CLARIFICATION_MISMATCH", result)

    def test_comparison_recheck_explains_pipeline_stop_and_keeps_raw_output(self):
        from reassess_comparison import recheck, unwrap_json_fence

        row = {"blueprint": {"ready": True}}
        intake = {
            "metrics": {"contract_valid": False, "parse_error": "Not a JSON object"},
            "eos_reached": True,
            "input_tokens": 120,
            "output_tokens": 80,
            "generation_seconds": 4.2,
            "llm_calls": 1,
        }
        original = {
            "task": "pipeline_to_code",
            "status": "ERROR",
            "raw_output": "",
            "metrics": {"task_score": 0},
            "error": "ValueError: Pipeline stopped because the predicted blueprint was invalid/incomplete",
            "input_tokens": 0,
            "output_tokens": 0,
            "generation_seconds": 0,
            "llm_calls": 0,
        }
        result = recheck(original, row, intake, None, None, {})
        self.assertEqual("BLOCKED_INVALID_BLUEPRINT", result["evaluation_status"])
        self.assertEqual("Not a JSON object", result["error"])
        self.assertEqual(120, result["input_tokens"])
        self.assertEqual(1, result["llm_calls"])
        self.assertEqual("ERROR", original["status"])
        self.assertEqual("", result["raw_output"])
        self.assertEqual(
            '{"ready": false}', unwrap_json_fence('```json\n{"ready": false}\n```')
        )
        prose = 'I guessed a region.\n```json\n{"ready": true}\n```'
        self.assertEqual(prose, unwrap_json_fence(prose))

    def test_code_preview_detects_unrequested_behavior_and_s3_helpers(self):
        from bridge import bridge_seeds, render_graph
        from preview_cases import records
        from preview_code import inspect

        cases = records(bridge_seeds())
        row = next(case for case in cases if case["scenario"] == "correction")
        files = render_graph(
            row["blueprint"]["resources"], "terraform", "ap-southeast-1"
        )["files"]
        original = files["main.tf"]
        files["main.tf"] = original.replace(
            'resource "aws_s3_bucket" "DataBucket" {',
            'resource "aws_s3_bucket" "DataBucket" {\n  force_destroy = true',
        )
        self.assertIn(
            "aws_s3_bucket.DataBucket/force_destroy",
            inspect(files, row["blueprint"], {})["unrequested_settings"],
        )
        files["main.tf"] = (
            original
            + """
resource "aws_s3_bucket_versioning" "UnrequestedBucketEdit" {
  bucket = "some-other-bucket"
  versioning_configuration { status = "Suspended" }
}
"""
        )
        self.assertEqual(1, inspect(files, row["blueprint"], {})["extra_resources"])
        row = next(case for case in cases if case["scenario"] == "short_followup")
        files = render_graph(
            row["blueprint"]["resources"], "cloudformation", "ap-southeast-1"
        )["files"]
        filename = next(iter(files))
        template = json.loads(files[filename])
        template["Resources"]["DataBucket"]["Properties"]["LifecycleConfiguration"] = {
            "Rules": [{"Status": "Enabled", "ExpirationInDays": 1}]
        }
        files[filename] = json.dumps(template)
        self.assertIn(
            "DataBucket/Properties/LifecycleConfiguration",
            inspect(files, row["blueprint"], {})["unrequested_settings"],
        )

    def test_code_preview_reference_properties_and_edit_preservation(self):
        from bridge import bridge_seeds, render_graph
        from preview_cases import records
        from preview_code import inspect

        cases = records(bridge_seeds())
        for row in cases:
            if row["blueprint"]["ready"]:
                blueprint = row["blueprint"]
                files = render_graph(
                    blueprint["resources"],
                    blueprint["output_format"],
                    blueprint["region"],
                )["files"]
                result = inspect(files, blueprint, row["input_files"])
                self.assertEqual(1.0, result["requirement_coverage"])
                self.assertTrue(result["parameters_ok"])
                self.assertTrue(result["baseline_preserved"])
        edit = next(row for row in cases if row["scenario"] == "code_edit")
        blueprint = edit["blueprint"]
        files = render_graph(blueprint["resources"], "terraform", blueprint["region"])[
            "files"
        ]
        files["main.tf"] = files["main.tf"].replace(
            'status = "Suspended"', 'status = "Suspended"\n    mfa_delete = "Enabled"'
        )
        self.assertFalse(
            inspect(files, blueprint, edit["input_files"])["baseline_preserved"]
        )
        files = render_graph(blueprint["resources"], "terraform", blueprint["region"])[
            "files"
        ]
        files["main.tf"] = files["main.tf"].replace("type = string", "type = number")
        self.assertFalse(
            inspect(files, blueprint, edit["input_files"])["baseline_preserved"]
        )

    def test_code_preview_detects_wrong_multiplicity_and_provider(self):
        from bridge import bridge_seeds
        from preview_cases import records
        from preview_code import inspect

        seed = next(
            row
            for row in bridge_seeds()
            if row["id"] == "bridge-isolated_vpc-terraform"
        )
        row = records(bridge_seeds())[0]
        code = seed["files"]["main.tf"].replace(
            'resource "aws_vpc" "Vpc" {', 'resource "aws_vpc" "Vpc" {\n  count = 2'
        )
        self.assertFalse(
            inspect({"main.tf": code}, row["blueprint"], {})[
                "resource_presence_verified"
            ]
        )
        code = code.replace("aws_vpc", "random_string")
        with self.assertRaisesRegex(ValueError, "default AWS provider"):
            inspect({"main.tf": code}, row["blueprint"], {})

    def test_blocked_code_case_never_calls_native_validator(self):
        from bridge import bridge_seeds
        from preview_cases import records
        from preview_code import code_answer, score_generation

        row = next(
            row for row in records(bridge_seeds()) if row["scenario"] == "contradiction"
        )
        result = score_generation(json.dumps(code_answer(row)), row, None, None, {})
        self.assertEqual(1.0, result["task_score"])
        bad = {
            "status": "generated",
            "files": {"main.tf": "not valid HCL"},
            "questions": [],
            "deployment_context": {"region": "ap-southeast-1"},
        }
        result = score_generation(json.dumps(bad), row, None, None, {})
        self.assertTrue(result["false_ready"])
        self.assertEqual(0.0, result["task_score"])

    def test_direct_generation_does_not_receive_blueprint_and_pipeline_cannot_fall_back_to_gold(
        self,
    ):
        from bridge import bridge_seeds
        from generation_prompts import code_messages
        from preview_cases import records

        row = records(bridge_seeds())[0]
        row["blueprint"]["gold_canary"] = "GOLD_REFERENCE_ONLY_5291"
        self.assertNotIn(
            "GOLD_REFERENCE_ONLY_5291",
            json.dumps(
                code_messages(row, [], "instruction_schema", "requirements_to_code")
            ),
        )
        with self.assertRaisesRegex(ValueError, "actual predicted blueprint"):
            code_messages(row, [], "instruction_schema", "pipeline_to_code")

    def test_preview_metrics_count_false_ready_and_invalid_json_as_failures(self):
        from copy import deepcopy

        from bridge import bridge_seeds
        from preview_cases import records
        from preview_metrics import score

        case = next(
            row
            for row in records(bridge_seeds())
            if row["scenario"] == "missing_detail"
        )
        correct = score(json.dumps(case["blueprint"]), case)
        self.assertEqual(1.0, correct["task_score"])
        predicted = deepcopy(case["blueprint"])
        predicted["ready"] = True
        unsafe = score(json.dumps(predicted), case)
        self.assertTrue(unsafe["false_ready"])
        self.assertFalse(unsafe["contract_valid"])
        self.assertEqual(0.0, unsafe["task_score"])
        self.assertEqual(0.0, score("not JSON", case)["task_score"])

    def test_preview_metrics_ignore_question_wording_but_detect_wrong_facts(self):
        from copy import deepcopy

        from bridge import bridge_seeds
        from preview_cases import records
        from preview_metrics import score

        case = next(
            row
            for row in records(bridge_seeds())
            if row["scenario"] == "missing_detail"
        )
        predicted = deepcopy(case["blueprint"])
        predicted["questions"][0]["question"] = "Please choose the missing IaC format."
        self.assertEqual(1.0, score(json.dumps(predicted), case)["facts_f1"])
        predicted["resources"][0]["properties"]["enable_dns_support"] = False
        result = score(json.dumps(predicted), case)
        self.assertLess(result["facts_f1"], 1.0)
        self.assertLess(result["gold_span_coverage"], 1.0)

    def test_preview_model_prompt_never_includes_target_gold_or_review_notes(self):
        from bridge import bridge_seeds
        from preview_cases import records
        from preview_compare import messages_for

        case = records(bridge_seeds())[0]
        case["blueprint"]["never_send_to_model"] = "GOLD_CANARY_4837"
        case["review_note"] = "REVIEW_CANARY_4938"
        serialized = json.dumps(messages_for(case, [], "instruction_schema"))
        self.assertNotIn("GOLD_CANARY_4837", serialized)
        self.assertNotIn("REVIEW_CANARY_4938", serialized)

    def test_preview_finalization_rejects_changed_reviewed_content_and_keeps_training_closed(
        self,
    ):
        from bridge import bridge_seeds
        from finalize_preview import finalize, semantic_content
        from preview_cases import records
        from readable import export, write_json

        case = next(
            row
            for row in records(bridge_seeds())
            if row["scenario"] == "assistant_proposal"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "preview"
            row = export([case], root)[0]
            write_json(
                root / "metadata/dataset-card.json",
                {"preview_double_check_complete": False},
            )
            review = {
                "id": "0001",
                "content_sha256": "not-the-reviewed-hash",
                "verdict": "accept",
                "checks": {
                    key: True
                    for key in (
                        "schema_and_quotes",
                        "semantic_coverage",
                        "unknowns_conflicts_readiness",
                        "observed_desired_separation",
                        "generation_alignment",
                    )
                },
                "note": "Test-scoped review decision",
            }
            decisions = {
                "scope": "agent_double_check_readable_preview",
                "reviewer": "test",
                "records": [review],
            }
            with self.assertRaisesRegex(ValueError, "Reviewed content changed"):
                finalize(root, decisions)
            review["content_sha256"] = data.digest(semantic_content(row))
            card = finalize(root, decisions)
            self.assertTrue(card["preview_double_check_complete"])
            self.assertFalse(card["formal_model_selection_allowed"])
            self.assertFalse(card["training_ready"])

    def test_curated_preview_has_grounded_labels_and_preserves_versioning_edit(self):
        from bridge import bridge_seeds
        from preview_cases import records

        cases = records(bridge_seeds())
        self.assertEqual(8, len(cases))
        self.assertEqual(5, sum(row["blueprint"]["ready"] for row in cases))
        for row in cases:
            data.validate_blueprint(
                row["blueprint"], row["conversation"], row["input_files"]
            )
        edit = next(row for row in cases if row["scenario"] == "code_edit")
        self.assertFalse(edit["blueprint"]["resources"][0]["properties"]["versioning"])
        self.assertTrue(
            edit["blueprint"]["observed_resources"][0]["properties"]["versioning"]
        )
        citation = next(
            item
            for item in edit["blueprint"]["evidence"]
            if item["path"] == "/observed_resources/0/properties/versioning"
        )
        self.assertEqual('status = "Enabled"', citation["quote"])

    def test_readable_export_aligns_case_ids_and_keeps_blocked_code_empty(self):
        import csv

        from bridge import bridge_seeds
        from preview_cases import records
        from readable import export

        case = next(
            row
            for row in records(bridge_seeds())
            if row["scenario"] == "missing_detail"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "dataset"
            exported = export([case], root)
            with (root / "index.csv").open(encoding="utf-8-sig", newline="") as stream:
                index = list(csv.DictReader(stream))
            self.assertEqual("0001", exported[0]["id"])
            self.assertEqual("input/0001.json", index[0]["input_file"])
            self.assertEqual("blueprint/0001.json", index[0]["blueprint_file"])
            self.assertEqual("", index[0]["code_dir"])
            self.assertFalse((root / "code/0001").exists())
            self.assertEqual(
                case["blueprint"],
                json.loads((root / index[0]["blueprint_file"]).read_text()),
            )

    def test_open_teacher_pilot_covers_scenarios_languages_and_formats(self):
        from bridge import bridge_seeds
        from open_teacher import pilot_jobs

        jobs = pilot_jobs(bridge_seeds())
        self.assertEqual(8, len(jobs))
        self.assertEqual(
            set(supervision.SCENARIOS), {scenario for _, _, scenario in jobs}
        )
        self.assertEqual({"vi", "en"}, {language for _, language, _ in jobs})
        self.assertEqual(
            {"terraform", "cloudformation"},
            {seed["source_format"] for seed, _, _ in jobs},
        )
        for seed, language, scenario in jobs:
            supervision.assignment(seed, language, scenario)

    def test_open_teacher_schema_allows_composition_but_forbids_a_model_written_blueprint(
        self,
    ):
        from jsonschema import Draft7Validator
        from open_teacher import composition_schema

        planned = supervision.assignment(self.seed(), "en", "complete_request")
        response = self.composition(planned)
        validator = Draft7Validator(composition_schema(planned))
        validator.validate(response)
        response["blueprint"] = planned["blueprint"]
        self.assertTrue(list(validator.iter_errors(response)))

    def recheck_row(self):
        seed = self.seed()
        planned = supervision.assignment(seed, "en", "complete_request")
        row = supervision.finish_assignment(planned, self.composition(planned))
        row.update(
            seed_id=seed["id"],
            family=seed["family"],
            language="en",
            scenario="complete_request",
            construction_method="fixed_blueprint_fact_composition_v2",
        )
        return row, seed

    def test_recheck_rejects_a_changed_target_even_with_valid_schema(self):
        from recheck import check_row

        row, seed = self.recheck_row()
        self.assertEqual("PASS", check_row(row, seed, supervision)["fixed_blueprint"])
        row["blueprint"]["resources"][0]["properties"]["name"] = "another-bucket"
        data.validate_blueprint(
            row["blueprint"], row["conversation"], row["input_files"]
        )
        with self.assertRaisesRegex(ValueError, "differs from its fixed"):
            check_row(row, seed, supervision)

    def test_recheck_rejects_an_omitted_fact_quote(self):
        from recheck import check_row

        row, seed = self.recheck_row()
        row["blueprint"]["evidence"] = [
            item for item in row["blueprint"]["evidence"] if item["path"] != "/cloud"
        ]
        data.validate_blueprint(
            row["blueprint"], row["conversation"], row["input_files"]
        )
        with self.assertRaisesRegex(ValueError, "Missing planned fact quotation"):
            check_row(row, seed, supervision)

    def test_recheck_refuses_a_modified_construction_snapshot(self):
        import hashlib
        import shutil

        from recheck import load_snapshot

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("blueprint_data.py", "supervision.py"):
                shutil.copyfile(
                    ROOT / "experiments/blueprint-dataset" / name, root / name
                )
            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "source_hashes": {
                            name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                            for name in ("blueprint_data.py", "supervision.py")
                        }
                    }
                )
            )
            expected = hashlib.sha256(manifest.read_bytes()).hexdigest()
            frozen = load_snapshot(root, manifest, expected)
            row, seed = self.recheck_row()
            self.assertEqual(
                row["blueprint"]["resources"],
                frozen.supervision.assignment(seed, "en", "complete_request")[
                    "blueprint"
                ]["resources"],
            )
            (root / "supervision.py").write_text(
                "raise RuntimeError('must not execute changed code')"
            )
            with self.assertRaisesRegex(ValueError, "source hash mismatch"):
                load_snapshot(root, manifest, expected)

    def test_native_reference_cannot_add_a_hidden_backend_or_parameter_default(self):
        from recheck import generation_context_issues

        seed = self.seed()
        self.assertEqual([], generation_context_issues(seed, data))
        seed["files"]["main.tf"] += (
            '\nterraform { backend "s3" { bucket="unrequested-state" key="state.tfstate" region="us-east-1" } }\nvariable "name" { default="unrequested-default" }'
        )
        issues = generation_context_issues(seed, data)
        self.assertTrue(any("Backend/cloud" in issue for issue in issues))
        self.assertTrue(any("defaults/constraints" in issue for issue in issues))

    def test_native_reference_cannot_add_a_hidden_cloudformation_deletion_policy(self):
        from recheck import generation_context_issues

        seed = self.seed()
        seed["source_format"] = "cloudformation"
        seed["files"] = {
            "template.json": json.dumps(
                {
                    "Resources": {
                        "Bucket": {
                            "Type": "AWS::S3::Bucket",
                            "Properties": {"BucketName": "team-data"},
                            "DeletionPolicy": "Delete",
                        }
                    }
                }
            )
        }
        self.assertTrue(
            any(
                "policies outside Properties" in issue
                for issue in generation_context_issues(seed, data)
            )
        )

    def test_adopted_visible_baseline_preserves_its_existing_context(self):
        from recheck import generation_context_issues

        seed = self.seed()
        seed["files"]["main.tf"] += (
            '\nterraform { backend "s3" { bucket="existing-state" key="state.tfstate" region="us-east-1" } }'
        )
        self.assertTrue(
            generation_context_issues(
                seed, data, visible_files=seed["files"], baseline_adopted=False
            )
        )
        self.assertEqual(
            [],
            generation_context_issues(
                seed, data, visible_files=seed["files"], baseline_adopted=True
            ),
        )
        self.assertTrue(
            generation_context_issues(
                seed, data, visible_files={}, baseline_adopted=True
            )
        )

    def test_prepared_notebooks_pin_inputs_and_native_job_has_no_secret_access(self):
        import hashlib
        import zipfile

        from prepare import build_label

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            seeds = root / "seeds"
            seeds.mkdir()
            (seeds / "seeds.jsonl").write_text(json.dumps(self.seed()) + "\n")
            build_label(root / "bundle", "test-owner", seeds, pipeline=True)
            dataset = root / "bundle/dataset"
            manifest = dataset / "label-input-manifest.json"
            expected = hashlib.sha256(manifest.read_bytes()).hexdigest()
            for folder, filename in (
                ("kernel", "blueprint-dataset.ipynb"),
                ("native-kernel", "native-preflight.ipynb"),
            ):
                notebook = json.loads((root / "bundle" / folder / filename).read_text())
                source = "".join(notebook["cells"][1]["source"])
                compile(source, filename, "exec")
                self.assertIn(expected, source)
                if folder == "native-kernel":
                    self.assertNotIn("UserSecretsClient", source)
                    self.assertIn("'--native-only'", source)
                    self.assertNotIn("'--teacher-model'", source)
            with zipfile.ZipFile(dataset / "blueprint-label-code.zip") as archive:
                self.assertIn("bridge.py", archive.namelist())
                self.assertIn("audit.py", archive.namelist())
                self.assertTrue(
                    all(not name.endswith(".env") for name in archive.namelist())
                )
                for name, expected in json.loads(manifest.read_text())[
                    "source_hashes"
                ].items():
                    self.assertEqual(
                        expected, hashlib.sha256(archive.read(name)).hexdigest()
                    )

    def test_native_failure_stops_before_provider_initialization(self):
        from types import SimpleNamespace

        import native_validate

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = {
                "files": {"main.tf": "malformed fixture"},
                "deployment_context": {"region": "us-east-1"},
            }
            with patch.object(
                native_validate.subprocess,
                "run",
                return_value=SimpleNamespace(
                    returncode=1, stdout="", stderr="syntax error"
                ),
            ) as run:
                result = native_validate.native_check(
                    project,
                    "terraform",
                    root / "project",
                    Path("/fixture/terraform"),
                    root / "cache",
                )
            self.assertEqual(1, run.call_count)
            self.assertEqual("FAIL", result["native_validate"])
            self.assertEqual("NOT_RUN", result["deploy"])

    def test_rejected_pilot_does_not_make_full_corpus_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            seeds = root / "seeds.jsonl"
            seeds.write_text(json.dumps(self.seed()) + "\n")
            output = root / "result"
            with (
                patch.object(
                    sys,
                    "argv",
                    ["run_pipeline.py", "--seeds", str(seeds), "--output", str(output)],
                ),
                patch.object(
                    pipeline,
                    "run_batch",
                    return_value={
                        "examples": 56,
                        "structural_fraction": 0.5,
                        "machine_acceptance_fraction": 0.2,
                    },
                ) as run,
                patch.object(
                    pipeline, "audit_corpus", return_value={"status": "TEST_ONLY"}
                ),
                patch("builtins.print"),
            ):
                pipeline.main()
            self.assertEqual(1, run.call_count)
            result = json.loads((output / "construction-result.json").read_text())
            self.assertEqual("PILOT_REJECTED_NO_FULL_CORPUS_CALLS", result["status"])
            self.assertFalse(result["training_started"])
            self.assertFalse(result["benchmark_started"])

    def test_authored_bridge_pairs_keep_the_same_neutral_resources(self):
        from bridge import bridge_seeds, verify_bridge

        rows = bridge_seeds()
        self.assertEqual(16, len(rows))
        for position in range(0, len(rows), 2):
            terraform, cfn = rows[position : position + 2]
            self.assertEqual(
                terraform["source_graph"]["resources"], cfn["source_graph"]["resources"]
            )
            self.assertEqual(terraform["family"], cfn["family"])
            self.assertIn("main.tf", terraform["files"])
            verify_bridge(terraform)
            verify_bridge(cfn)
        altered = json.loads(json.dumps(rows[0]))
        altered["files"]["main.tf"] += "# edited"
        with self.assertRaisesRegex(ValueError, "immutable neutral graph"):
            verify_bridge(altered)

    def test_bucket_bridge_preserves_native_security_properties(self):
        from bridge import bridge_seeds

        terraform, cfn = [
            row for row in bridge_seeds() if "private_versioned_bucket" in row["id"]
        ]
        parsed = data.read_hcl(terraform["files"]["main.tf"])
        resources = {
            kind: names for block in parsed["resource"] for kind, names in block.items()
        }
        self.assertEqual(
            {
                "aws_s3_bucket",
                "aws_s3_bucket_versioning",
                "aws_s3_bucket_server_side_encryption_configuration",
                "aws_s3_bucket_public_access_block",
            },
            set(resources),
        )
        self.assertIn('status = "Enabled"', terraform["files"]["main.tf"])
        self.assertIn('sse_algorithm = "AES256"', terraform["files"]["main.tf"])
        properties = json.loads(cfn["files"]["template.json"])["Resources"][
            "DataBucket"
        ]["Properties"]
        self.assertEqual("Enabled", properties["VersioningConfiguration"]["Status"])
        self.assertTrue(all(properties["PublicAccessBlockConfiguration"].values()))
        self.assertEqual(
            "AES256",
            properties["BucketEncryption"]["ServerSideEncryptionConfiguration"][0][
                "ServerSideEncryptionByDefault"
            ]["SSEAlgorithm"],
        )

    def test_database_bridge_keeps_password_parameter_and_snapshot_policy(self):
        from bridge import bridge_seeds

        terraform, cfn = [
            row for row in bridge_seeds() if "private_multi_az_database" in row["id"]
        ]
        parsed = data.read_hcl(terraform["files"]["main.tf"])
        variables = {
            key: value for block in parsed["variable"] for key, value in block.items()
        }
        self.assertTrue(variables["DbPassword"]["sensitive"])
        template = json.loads(cfn["files"]["template.json"])
        self.assertTrue(template["Parameters"]["DbPassword"]["NoEcho"])
        self.assertNotIn("FinalSnapshotId", template["Parameters"])
        database = template["Resources"]["Database"]
        self.assertEqual("Snapshot", database["DeletionPolicy"])
        self.assertEqual(
            {"Ref": "DbPassword"}, database["Properties"]["MasterUserPassword"]
        )
        self.assertEqual(
            {"Ref": "DbSubnets"}, database["Properties"]["DBSubnetGroupName"]
        )
        self.assertFalse(database["Properties"]["PubliclyAccessible"])

    def test_bridge_survives_job_filter_and_unsafe_edits_use_no_api_job(self):
        from bridge import bridge_seeds

        rows = bridge_seeds()
        jobs, rejected = label.prepare_jobs(
            rows, 16, ["vi"], ["complete_request", "code_edit"]
        )
        self.assertEqual(16, sum(job[2] == "complete_request" for job in jobs))
        self.assertTrue(any(row.get("scenario") == "code_edit" for row in rejected))
        instance = next(
            row for row in rows if row["id"] == "bridge-isolated_instance-terraform"
        )
        task = supervision.assignment(instance, "vi", "code_edit")
        # A description edit must not toggle DNS or silently change network access.
        self.assertEqual(
            "Updated configuration description",
            task["blueprint"]["resources"][2]["properties"]["description"],
        )
        self.assertTrue(
            task["blueprint"]["resources"][0]["properties"]["enable_dns_support"]
        )

    def test_bridge_native_target_reflects_the_desired_code_edit(self):
        from bridge import bridge_seeds

        seed = next(
            row
            for row in bridge_seeds()
            if row["id"] == "bridge-isolated_instance-terraform"
        )
        planned = supervision.assignment(seed, "vi", "code_edit")
        blueprint = planned["blueprint"]
        self.assertTrue(blueprint["ready"])
        project = targets.native_project(seed, blueprint)
        self.assertIn(
            'description = "Updated configuration description"',
            project["files"]["main.tf"],
        )
        self.assertEqual("NOT_RUN", project["validation"]["native_validate"])

    def test_fixed_region_requirement_cannot_be_ready_with_no_region(self):
        blueprint = data.source_blueprint(self.seed()["source_graph"], "terraform")
        blueprint["constraints"]["require_fixed_region"] = True
        with self.assertRaisesRegex(ValueError, "Readiness"):
            data.validate_blueprint(blueprint)

    def test_reference_project_cannot_silently_change_the_requested_region(self):
        source = 'provider "aws" { region="us-west-2" }\nresource "aws_s3_bucket" "data" { bucket="team-data" }'
        blueprint = data.source_blueprint(
            data.read_source(source, "terraform"), "terraform"
        )
        blueprint["region"] = "ap-southeast-1"
        with self.assertRaisesRegex(ValueError, "provider region contradicts"):
            targets.native_project(
                {"source_format": "terraform", "files": {"main.tf": source}}, blueprint
            )

    def test_parameterized_provider_gets_the_explicit_region_binding(self):
        source = 'provider "aws" { region=var.aws_region }\nresource "aws_s3_bucket" "data" { bucket="team-data" }'
        blueprint = data.source_blueprint(
            data.read_source(source, "terraform"), "terraform"
        )
        blueprint["region"] = "eu-central-1"
        project = targets.native_project(
            {"source_format": "terraform", "files": {"main.tf": source}}, blueprint
        )
        self.assertEqual(
            {"aws_region": "eu-central-1"},
            json.loads(project["files"]["terraform.tfvars.json"]),
        )

    def seed(self):
        code = 'resource "aws_s3_bucket" "data" { bucket="team-data" }'
        graph = data.read_source(code, "terraform")
        return {
            "id": "test-source",
            "source_format": "terraform",
            "artifact_scope": "source_file_fragment",
            "files": {"main.tf": code},
            "source_graph": {k: v for k, v in graph.items() if k != "parsed"},
            "family": "test-family",
        }

    def composition(self, planned):
        import json

        text = "; ".join(
            json.dumps(fact["value"], ensure_ascii=False) for fact in planned["facts"]
        )
        return {
            "conversation": [{"role": "user", "content": text}],
            "quotes": {
                fact["id"]: {
                    "source": fact["required_source"],
                    "quote": json.dumps(fact["value"], ensure_ascii=False),
                }
                for fact in planned["facts"]
            },
        }

    def test_unsupported_source_cannot_enter_a_model_job(self):
        valid = self.seed()
        invalid = {
            "id": "unsupported",
            "source_format": "cloudformation",
            "files": {
                "main.yaml": "Resources:\n  Fn:\n    Type: AWS::Lambda::Function\n    Properties:\n      Code:\n        ZipFile: !Rain::Embed handler.py\n"
            },
        }
        jobs, rejected = label.prepare_jobs(
            [invalid, valid], 2, ["vi"], ["complete_request"]
        )
        self.assertEqual(["test-source"], [job[0]["id"] for job in jobs])
        self.assertEqual(["unsupported"], [row["seed_id"] for row in rejected])

    def test_teacher_cannot_change_a_preconstructed_blueprint(self):
        planned = supervision.assignment(self.seed(), "en", "complete_request")
        response = self.composition(planned)
        result = supervision.finish_assignment(planned, response)
        self.assertEqual(
            planned["blueprint"]["resources"], result["blueprint"]["resources"]
        )
        self.assertEqual([], planned["blueprint"]["evidence"])
        self.assertTrue(
            all(row["path"].startswith("/") for row in result["blueprint"]["evidence"])
        )
        response["blueprint"] = {"invented": True}
        with self.assertRaisesRegex(ValueError, "only conversation"):
            supervision.finish_assignment(planned, response)

    def test_hidden_region_is_absent_and_cannot_leak_into_missing_detail_input(self):
        with patch.object(supervision, "digest", return_value="0" * 64):
            planned = supervision.assignment(self.seed(), "vi", "missing_detail")
        self.assertIsNone(planned["blueprint"]["region"])
        self.assertNotIn("/region", [row["path"] for row in planned["facts"]])
        response = self.composition(planned)
        response["conversation"][0]["content"] += " us-east-1"
        with self.assertRaisesRegex(ValueError, "Omitted region leaked"):
            supervision.finish_assignment(planned, response)

    def test_literal_availability_zone_requires_its_region_and_another_missing_field(
        self,
    ):
        seed = self.seed()
        code = 'resource "aws_subnet" "app" { vpc_id="vpc-test" cidr_block="10.0.1.0/24" availability_zone="us-west-2a" }'
        seed["files"] = {"main.tf": code}
        seed["source_graph"] = data.read_source(code, "terraform")
        planned = supervision.assignment(seed, "en", "missing_detail")
        self.assertEqual("us-west-2", planned["blueprint"]["region"])
        self.assertEqual("/output_format", planned["omitted_path"])
        self.assertEqual("unspecified", planned["blueprint"]["output_format"])
        self.assertFalse(planned["blueprint"]["ready"])
        response = self.composition(planned)
        response["conversation"][0]["content"] += " Terraform"
        with self.assertRaisesRegex(ValueError, "Omitted output format leaked"):
            supervision.finish_assignment(planned, response)

    def test_assistant_suggestion_does_not_become_a_desired_resource(self):
        planned = supervision.assignment(self.seed(), "vi", "assistant_proposal")
        self.assertEqual([], planned["blueprint"]["resources"])
        self.assertTrue(planned["blueprint"]["proposals"])
        self.assertFalse(planned["blueprint"]["ready"])

    def test_project_assembly_declares_parameters_without_inventing_defaults(self):
        source = (
            'resource "aws_instance" "web" { instance_type=var.kind ami=var.image }'
        )
        graph = data.read_source(source, "terraform")
        blueprint = data.source_blueprint(graph, "terraform")
        blueprint["region"] = "ap-southeast-1"
        project = targets.native_project(
            {"source_format": "terraform", "files": {"main.tf": source}}, blueprint
        )
        self.assertEqual(source, project["files"]["main.tf"])
        self.assertEqual(
            {"kind", "image"},
            {
                name
                for block in data.read_hcl(project["files"]["magi-parameters.tf"])[
                    "variable"
                ]
                for name in block
            },
        )
        self.assertNotIn("default", project["files"]["magi-parameters.tf"])
        self.assertEqual("NOT_RUN", project["validation"]["native_validate"])
        self.assertEqual("NOT_RUN", project["validation"]["deploy"])

    def test_fragment_with_missing_resource_context_is_rejected_for_generation(self):
        source = 'resource "aws_subnet" "web" { vpc_id=aws_vpc.main.id cidr_block="10.0.1.0/24" }'
        blueprint = data.source_blueprint(
            data.read_source(source, "terraform"), "terraform"
        )
        blueprint["region"] = "ap-southeast-1"
        with self.assertRaisesRegex(ValueError, "resources not included"):
            targets.native_project(
                {"source_format": "terraform", "files": {"main.tf": source}}, blueprint
            )

    def test_project_region_is_not_taken_from_unapproved_proposals(self):
        source = 'resource "aws_s3_bucket" "data" { bucket="team-data" }'
        blueprint = data.source_blueprint(
            data.read_source(source, "terraform"), "terraform"
        )
        blueprint["proposals"] = [
            {
                "path": "/region",
                "value": "us-east-1",
                "reason": "Suggested region, not approved",
            }
        ]
        with self.assertRaisesRegex(ValueError, "explicit region"):
            targets.native_project(
                {"source_format": "terraform", "files": {"main.tf": source}}, blueprint
            )

    def test_source_alignment_does_not_accept_a_changed_requirement(self):
        source = 'resource "aws_instance" "web" { instance_type="t3.micro" }'
        blueprint = data.source_blueprint(
            data.read_source(source, "terraform"), "terraform"
        )
        seed = {"source_format": "terraform", "files": {"main.tf": source}}
        self.assertTrue(targets.source_matches_desired(seed, blueprint))
        blueprint["resources"][0]["properties"]["instance_type"] = "t3.large"
        self.assertFalse(targets.source_matches_desired(seed, blueprint))

    def test_external_preprocessor_is_not_mistaken_for_deployable_cfn(self):
        source = "Resources:\n  Function:\n    Type: AWS::Lambda::Function\n    Properties:\n      Code:\n        ZipFile:\n          Fn::Rain::Embed: handler.py\n"
        with self.assertRaisesRegex(ValueError, "Unsupported CloudFormation intrinsic"):
            data.read_source(source, "cloudformation")

    def test_cfn_region_pseudo_parameter_is_not_a_resource(self):
        source = "Resources:\n  Bucket:\n    Type: AWS::S3::Bucket\n    Properties:\n      BucketName: !Ref AWS::Region\n"
        resource = data.read_source(source, "cloudformation")["resources"][0]
        self.assertEqual({"parameter": "AWS::Region"}, resource["properties"]["name"])

    def test_interpolated_string_retains_its_source_language(self):
        source = 'resource "aws_s3_bucket" "data" { bucket="team-${var.env}" }'
        name = data.read_source(source, "terraform")["resources"][0]["properties"][
            "name"
        ]
        self.assertEqual("terraform", name["expression"]["source_format"])
        self.assertIn("${var.env}", name["expression"]["text"])

    def test_tf_and_cfn_preserve_equivalent_literal_properties(self):
        tf = 'resource "aws_instance" "web" { ami="ami-example" instance_type="t3.micro" }'
        cfn = "AWSTemplateFormatVersion: 2010-09-09\nResources:\n  Web:\n    Type: AWS::EC2::Instance\n    Properties:\n      ImageId: ami-example\n      InstanceType: t3.micro\n"
        left = data.read_source(tf, "terraform")["resources"][0]
        right = data.read_source(cfn, "cloudformation")["resources"][0]
        self.assertEqual(left["type"], right["type"])
        self.assertEqual(left["properties"], right["properties"])
        self.assertEqual(
            {"image_id": "ami-example", "instance_type": "t3.micro"}, left["properties"]
        )

    def test_symbolic_parameters_remain_parameters_not_invented_literals(self):
        tf = 'variable "kind" { type=string }\nresource "aws_instance" "web" { instance_type=var.kind }'
        cfn = "Parameters:\n  kind:\n    Type: String\nResources:\n  Web:\n    Type: AWS::EC2::Instance\n    Properties:\n      InstanceType: !Ref kind\n"
        for source, fmt in [(tf, "terraform"), (cfn, "cloudformation")]:
            resource = data.read_source(source, fmt)["resources"][0]
            self.assertEqual(
                {"parameter": "kind"}, resource["properties"]["instance_type"]
            )

    def test_backend_expression_is_preserved_instead_of_evaluated(self):
        tf = 'resource "aws_instance" "web" { instance_type=var.large ? "t3.large" : "t3.micro" }'
        value = data.read_source(tf, "terraform")["resources"][0]["properties"][
            "instance_type"
        ]
        self.assertEqual("terraform", value["expression"]["source_format"])
        self.assertIn("var.large", value["expression"]["text"])

    def test_unsupported_types_are_not_silently_dropped(self):
        with self.assertRaisesRegex(ValueError, "Unsupported resource type"):
            data.read_source('resource "aws_redshift_cluster" "db" {}', "terraform")

    def test_pending_question_closes_generation_gate(self):
        blueprint = data.source_blueprint(
            data.read_source(
                'resource "aws_s3_bucket" "data" { bucket="team-data" }', "terraform"
            ),
            "terraform",
        )
        blueprint["questions"] = [
            {"path": "/region", "question": "Which region?", "blocking": True}
        ]
        with self.assertRaisesRegex(ValueError, "Readiness"):
            data.validate_blueprint(blueprint)
        blueprint["ready"] = False
        data.validate_blueprint(blueprint)

    def test_assistant_proposal_cannot_supply_user_evidence(self):
        blueprint = data.empty_blueprint()
        blueprint["evidence"] = [
            {"path": "/output_format", "source": "turn:1", "quote": "Terraform"}
        ]
        conversation = [
            {"role": "user", "content": "I need hosting."},
            {"role": "assistant", "content": "Use Terraform."},
            {"role": "user", "content": "What are the options?"},
        ]
        with self.assertRaisesRegex(ValueError, "visible user turn"):
            data.validate_blueprint(blueprint, conversation, {})

    def test_code_context_is_a_valid_source_only_if_attached_exactly(self):
        blueprint = data.empty_blueprint()
        blueprint["observed_resources"] = data.read_source(
            'resource "aws_s3_bucket" "data" { bucket="team-data" }', "terraform"
        )["resources"]
        blueprint["evidence"] = [
            {
                "path": "/observed_resources/0/properties/name",
                "source": "file:main.tf",
                "quote": 'bucket="team-data"',
            }
        ]
        conversation = [{"role": "user", "content": "Inspect the attached file."}]
        with self.assertRaisesRegex(ValueError, "visible user turn"):
            data.validate_blueprint(blueprint, conversation, {})
        data.validate_blueprint(
            blueprint,
            conversation,
            {"main.tf": 'resource "aws_s3_bucket" "data" { bucket="team-data" }'},
        )

    def test_json_yaml_templates_have_the_same_program_fingerprint(self):
        yaml_source = "Resources:\n  Queue:\n    Type: AWS::SQS::Queue\n    Properties:\n      QueueName: work\n"
        json_source = '{"Resources":{"Queue":{"Type":"AWS::SQS::Queue","Properties":{"QueueName":"work"}}}}'
        self.assertEqual(
            data.code_fingerprint(yaml_source, "cloudformation"),
            data.code_fingerprint(json_source, "cloudformation"),
        )
