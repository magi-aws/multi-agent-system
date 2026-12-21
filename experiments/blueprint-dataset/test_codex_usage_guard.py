"""Usage failures must never trigger a model retry or account mutation."""

import copy
from datetime import UTC, datetime, timedelta
import fcntl
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import codex_usage_guard as guard
from codex_usage_guard import filtered_limits, probe, usage_allowed


class UsageGuardTest(unittest.TestCase):
    def allowed(self):
        return {"account": {"type": "chatgpt"}, "ordinaryUsageAllowed": True,
                "rateLimits": {"primary": {"usedPercent": 16},
                               "rateLimitReachedType": None}}

    def test_explicit_backend_permission_required(self):
        for value in [None, False, "true", 1]:
            snapshot = self.allowed()
            snapshot["ordinaryUsageAllowed"] = value
            self.assertFalse(usage_allowed(snapshot))
        self.assertTrue(usage_allowed(self.allowed()))

    def test_actual_exhausted_workspace_stays_waiting(self):
        snapshot = self.allowed()
        snapshot.update(ordinaryUsageAllowed=False)
        snapshot["rateLimits"].update(rateLimitReachedType="workspace_owner_credits_depleted",
                                     credits={"hasCredits": False, "unlimited": False})
        self.assertFalse(usage_allowed(snapshot))

    def test_other_limit_blocks_even_if_primary_permission_true(self):
        for field, value in [("primary", {"usedPercent": 100}),
                             ("secondary", {"usedPercent": 100}),
                             ("spendControlReached", True),
                             ("rateLimitReachedType", "workspace_member_usage_limit_reached"),
                             ("individualLimit", {"limit": "100", "remainingPercent": 0})]:
            snapshot = self.allowed()
            snapshot["rateLimits"][field] = value
            self.assertFalse(usage_allowed(snapshot))
            snapshot = self.allowed()
            snapshot["rateLimitsByLimitId"] = {"codex": {field: value}}
            self.assertFalse(usage_allowed(snapshot))

    def test_unavailable_or_non_chatgpt_account_stays_waiting(self):
        for account in [None, {}, {"type": "apiKey"}]:
            snapshot = self.allowed()
            snapshot["account"] = account
            self.assertFalse(usage_allowed(snapshot))
        for key in ["probe_errors", "timed_out_request_ids"]:
            snapshot = self.allowed()
            snapshot[key] = [1]
            self.assertFalse(usage_allowed(snapshot))

    def test_filtered_snapshot_drops_identity_and_tokens(self):
        raw = {"accountId": "private-id", "access_token": "private-token",
               "ordinaryUsageAllowed": False, "rateLimits": {
                   "primary": {"usedPercent": 100, "private_field": "private-token"},
                   "credits": {"hasCredits": False, "token": "private-token"}}}
        original = copy.deepcopy(raw)
        filtered = filtered_limits(raw)
        self.assertNotIn("private", str(filtered))
        self.assertEqual(raw, original)

    def test_rpc_probe_uses_only_read_methods_and_filters_live_responses(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cli = root / "fake-codex"
            cli.write_text(f"#!{sys.executable}\n" + '''
import json
import sys
from pathlib import Path
for line in sys.stdin:
    request = json.loads(line)
    with Path(__file__).with_suffix('.requests').open('a') as log:
        log.write(json.dumps(request) + '\\n')
    method = request['method']
    if method == 'initialize':
        result = {}
    elif method == 'account/read':
        result = {'account': {'type': 'chatgpt', 'planType': 'team',
                             'email': 'private@example.invalid'}}
    elif method == 'account/rateLimits/read':
        result = {'accountId': 'private-id', 'ordinaryUsageAllowed': False,
                  'rateLimits': {'rateLimitReachedType': 'workspace_owner_credits_depleted'}}
    elif method == 'initialized':
        continue
    else:
        raise RuntimeError('Unexpected mutation or model request')
    print(json.dumps({'id': request['id'], 'result': result}), flush=True)
''')
            cli.chmod(0o700)
            snapshot = probe(cli, root, timeout=5)
            self.assertFalse(snapshot["resume_allowed"])
            self.assertFalse(snapshot["ordinaryUsageAllowed"])
            self.assertNotIn("private", str(snapshot))
            requests = [json.loads(line) for line in cli.with_suffix('.requests').read_text().splitlines()]
            self.assertEqual([request['method'] for request in requests],
                             ['initialize', 'initialized', 'account/read', 'account/rateLimits/read'])
            self.assertFalse(requests[2]['params']['refreshToken'])


class WaitingRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        repo = root / "repo"
        (repo / ".git").mkdir(parents=True)
        task = repo / "task.md"
        task.write_text("Review the existing snapshots; do not select a student model yet.\n")
        artifacts = root / "artifacts"
        job = artifacts / "guard"
        job.mkdir(parents=True)
        self.args = SimpleNamespace(cli=Path(sys.executable), repo=repo, artifacts=artifacts,
            job=job, task=task, thread="01a293cf-94d3-7150-abd7-c030b413b921",
            poll_seconds=60, wait_seconds=60, run_seconds=60, recover_wait=True)

    def current(self):
        return json.loads((self.args.job / "status.json").read_text())

    def test_waiting_recovery_keeps_original_deadline_and_task(self):
        original, allowed = guard.wait_receipt(self.args, False)
        self.assertTrue(allowed)
        self.args.task.write_text("Changed working-copy document must not replace the sealed task.")
        recovered, allowed = guard.wait_receipt(self.args, True)
        self.assertTrue(allowed)
        self.assertEqual(recovered["wait_deadline"], original["wait_deadline"])
        self.assertEqual(recovered["task_sha256"], original["task_sha256"])
        self.assertEqual(recovered["wait_recoveries"], 1)
        self.assertEqual(recovered["model_resume_attempts"], 0)

    def test_expired_wait_does_not_probe_or_launch(self):
        receipt, _ = guard.wait_receipt(self.args, False)
        receipt["wait_deadline"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        guard.write_json(self.args.job / "status.json", receipt)
        with patch.object(guard, "probe") as probe_mock, patch.object(guard.subprocess, "Popen") as child:
            guard.run_locked(self.args, True)
            probe_mock.assert_not_called()
            child.assert_not_called()
        self.assertEqual(self.current()["status"], "WAIT_EXPIRED_NO_MODEL_CALL")

    def test_launch_reservation_survives_crash_before_child_handle(self):
        def launch(*args, **kwargs):
            self.assertEqual(self.current()["status"], "STARTING_WORKER")
            self.assertEqual(self.current()["model_resume_attempts"], 1)
            raise OSError("Simulated interruption before a child handle is returned")
        with patch.object(guard, "probe", return_value={"resume_allowed": True}), \
                patch.object(guard.subprocess, "Popen", side_effect=launch) as child:
            with self.assertRaises(OSError):
                guard.run_locked(self.args, False)
            guard.run_locked(self.args, True)
            self.assertEqual(child.call_count, 1)

    def test_failed_worker_is_never_automatically_retried(self):
        with patch.object(guard, "probe", return_value={"resume_allowed": True}), \
                patch.object(guard.subprocess, "Popen") as child:
            child.return_value.pid = 12345
            child.return_value.wait.return_value = 1
            guard.run_locked(self.args, False)
            guard.run_locked(self.args, True)
            self.assertEqual(child.call_count, 1)
        receipt = self.current()
        self.assertEqual(receipt["status"], "WORKER_EXITED")
        self.assertEqual(receipt["exit_code"], 1)
        self.assertFalse(receipt["dataset_completion_proven"])

    def test_reboot_after_model_start_marks_interruption_without_retry(self):
        receipt, _ = guard.wait_receipt(self.args, False)
        receipt.update(status="WORKER_RUNNING", model_resume_attempts=1, worker_boot_id="previous-boot")
        guard.write_json(self.args.job / "status.json", receipt)
        with patch.object(guard, "boot_id", return_value="new-boot"), \
                patch.object(guard, "probe") as probe_mock, patch.object(guard.subprocess, "Popen") as child:
            guard.run_locked(self.args, True)
            probe_mock.assert_not_called()
            child.assert_not_called()
        self.assertEqual(self.current()["status"], "WORKER_INTERRUPTED_BY_REBOOT_NO_RETRY")

    def test_changed_budget_source_or_legacy_receipt_cannot_recover(self):
        receipt, _ = guard.wait_receipt(self.args, False)
        for key, value in [("run_cap_seconds", 120), ("guard_script_sha256", "changed"), ("schema_version", 1)]:
            changed = dict(receipt, **{key: value})
            guard.write_json(self.args.job / "status.json", changed)
            with self.assertRaises(ValueError):
                guard.wait_receipt(self.args, True)

    def test_live_lock_owner_prevents_a_second_guard(self):
        with (self.args.job / "guard.lock").open("a") as owner:
            fcntl.flock(owner.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(guard.os, "geteuid", return_value=1000), \
                    patch.object(guard.Path, "home", return_value=Path("/home/ubuntu")), \
                    patch.object(guard, "run_locked") as execute:
                guard.run(self.args)
                execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
