import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from iac_agent.contracts import RequestError
from iac_agent.deployment import DeploymentService, DeploymentStore
from iac_agent.terraform import bindings_for, render, sha256
from iac_agent.catalog import fixture_intake, parse_intake, ready


RUN_ID = "1" * 32
ACCOUNT_ID = "123456789012"
PLAN_HASH = "a" * 64
REQUEST = "Tạo S3 private ở Singapore và bật versioning."


def deployable_run(lockfile: str):
    facts, unsupported = parse_intake(fixture_intake(REQUEST, []))
    spec, questions, assumptions = ready(facts, unsupported)
    if questions:
        raise AssertionError("fixture request unexpectedly requires clarification")
    source = render(bindings_for(spec), spec)
    return {
        "run_id": RUN_ID,
        "run_version": 7,
        "status": "SUCCEEDED",
        "files": {
            "main.tf": source,
            ".terraform.lock.hcl": lockfile,
            "manifest.json": json.dumps({
                "profile": "terraform",
                "candidate_sha256": sha256(source),
                "artifacts": {
                    "main.tf": {"sha256": sha256(source)},
                    ".terraform.lock.hcl": {"sha256": sha256(lockfile)},
                },
            }),
        },
        "report": {
            "profile": "terraform",
            "candidate_sha256": sha256(source),
            "checks": [
                {"id": "terraform.init", "required": True, "status": "PASS"},
                {"id": "terraform.validate", "required": True, "status": "PASS"},
                {"id": "dod.workloads", "required": True, "status": "PASS"},
            ],
        },
    }


class DeploymentStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = getattr(self, "database", Path(self.temp.name) / "runs.sqlite")
        self.store = DeploymentStore(self.db)
        self.value, created = self.store.create(RUN_ID, ACCOUNT_ID)
        self.assertTrue(created)
        self.store.update(self.value["deployment_id"], "PLANNING", "AWAITING_APPROVAL",
                          plan_sha256=PLAN_HASH, plan_expires_at="2999-01-01T00:00:00+00:00")

    def tearDown(self):
        self.temp.cleanup()

    def test_apply_requires_current_version_and_exact_plan_hash(self):
        identifier = self.value["deployment_id"]
        with self.assertRaises(RequestError):
            self.store.approve(identifier, 1, "b" * 64)
        approved = self.store.approve(identifier, 2, PLAN_HASH)
        self.assertEqual("APPLYING", approved["status"])
        self.assertEqual(3, approved["run_version"])

    def test_expired_plan_is_persisted_as_expired(self):
        identifier = self.value["deployment_id"]
        self.store.update(identifier, "AWAITING_APPROVAL", "AWAITING_APPROVAL",
                          plan_expires_at="2000-01-01T00:00:00+00:00")
        current = self.store.get(identifier)
        with self.assertRaisesRegex(RequestError, "expired"):
            self.store.approve(identifier, current["run_version"], PLAN_HASH)
        self.assertEqual("EXPIRED", self.store.get(identifier)["status"])

    def test_restart_does_not_retry_an_interrupted_apply(self):
        identifier = self.value["deployment_id"]
        self.store.approve(identifier, 2, PLAN_HASH)
        restarted = DeploymentStore(self.db)
        value = restarted.get(identifier)
        self.assertEqual("RECONCILIATION_REQUIRED", value["status"])
        self.assertEqual("APPLY_OUTCOME_UNKNOWN", value["error"]["code"])

    def test_expired_saved_plan_is_marked_for_private_file_cleanup(self):
        identifier = self.value["deployment_id"]
        self.store.update(identifier, "AWAITING_APPROVAL", "AWAITING_APPROVAL",
                          plan_expires_at="2000-01-01T00:00:00+00:00")
        self.assertEqual([identifier], self.store.expire_due())
        self.assertEqual("EXPIRED", self.store.get(identifier)["status"])


class DeploymentGateTests(unittest.TestCase):
    def test_requires_terraform_with_s3_lockfile_support(self):
        with patch("iac_agent.deployment.subprocess.run", return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout=b'{"terraform_version":"1.9.9"}')):
            with self.assertRaisesRegex(ValueError, "1.10"):
                DeploymentService._require_s3_lockfile_support("/terraform")
        with patch("iac_agent.deployment.subprocess.run", return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout=b'{"terraform_version":"1.10.0"}')):
            DeploymentService._require_s3_lockfile_support("/terraform")

    def test_terraform_subprocess_receives_aws_identity_but_not_application_secrets(self):
        service = object.__new__(DeploymentService)
        with patch.dict(os.environ, {"AWS_REGION": "us-east-1", "AWS_SECRET_ACCESS_KEY": "aws-secret",
                "IAC_API_TOKEN": "app-secret", "DEEPSEEK_API_KEY": "llm-secret", "TF_VAR_private": "old-value"}, clear=True):
            env = service._environment(Path("/private/terraform.rc"))
        self.assertEqual("us-east-1", env["AWS_REGION"])
        self.assertEqual("aws-secret", env["AWS_SECRET_ACCESS_KEY"])
        for key in ("IAC_API_TOKEN", "DEEPSEEK_API_KEY", "TF_VAR_private"):
            self.assertNotIn(key, env)

    def test_only_hash_verified_terraform_validated_artifacts_are_deployable(self):
        with tempfile.TemporaryDirectory() as directory:
            lockfile = "provider lock contents\n"
            lock_path = Path(directory) / ".terraform.lock.hcl"
            lock_path.write_text(lockfile, encoding="utf-8")
            service = object.__new__(DeploymentService)
            service.lockfile = lock_path
            source, region, variables = service._verified_source(deployable_run(lockfile))
            self.assertEqual("ap-southeast-1", region)
            self.assertEqual(render(
                bindings_for(ready(*parse_intake(fixture_intake(REQUEST, [])))[0]),
                ready(*parse_intake(fixture_intake(REQUEST, [])))[0]
            ), source)
            self.assertEqual(set(), variables)

            run = deployable_run(lockfile)
            run["report"]["checks"][1]["status"] = "UNKNOWN"
            with self.assertRaisesRegex(RequestError, "Every required"):
                service._verified_source(run)

    def test_plan_summary_contains_actions_but_not_resource_values(self):
        summary = DeploymentService._summarize(json.dumps({
            "resource_changes": [{
                "address": "aws_s3_bucket.app",
                "change": {"actions": ["create"], "after": {"secret": "must-not-be-returned"}},
            }],
            "output_changes": {"credentials": {"after": "must-not-be-returned"}},
        }).encode())
        self.assertEqual({"create": 1, "update": 0, "delete": 0, "replace": 0, "read": 0}, summary["action_counts"])
        self.assertNotIn("must-not-be-returned", json.dumps(summary))


if __name__ == "__main__":
    unittest.main()
