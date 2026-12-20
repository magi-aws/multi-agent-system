"""Usage failures must never trigger a model retry or account mutation."""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
