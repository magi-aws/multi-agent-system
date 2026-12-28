"""Role separation and credential rotation preserve rate-limit evidence."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from iac_agent.requirements.registry import ModelRegistry, RetryingClient, cost_bounds
from iac_agent.requirements.runtime import JsonClient

ROOT = Path(__file__).resolve().parents[1]


class RequirementsRegistryTests(unittest.TestCase):
    def test_roles_can_resolve_independent_models_without_serializing_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = ModelRegistry(
                ROOT / "config/requirements-models.yaml",
                {"DEEPSEEK_API_KEY": "test-key"},
                Path(directory),
            )
            roles = registry.profile("flash_pro_critic")
            self.assertEqual("deepseek-flash", roles["extractor"].model_id)
            self.assertEqual("deepseek-v4-pro", roles["critic"].model_id)
            self.assertIs(roles["extractor"], roles["synthesizer"])

    def test_transient_retry_rotates_configured_keys_and_records_both_attempts(self):
        seen = []

        def endpoint(request, timeout):
            seen.append(request.get_header("Authorization"))
            if len(seen) == 1:
                raise HTTPError(
                    request.full_url,
                    429,
                    "rate limited",
                    {"Retry-After": "0"},
                    io.BytesIO(b""),
                )
            return io.BytesIO(
                json.dumps(
                    {
                        "choices": [
                            {"finish_reason": "stop", "message": {"content": "{}"}}
                        ],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 2},
                    }
                ).encode()
            )

        with (
            tempfile.TemporaryDirectory() as directory,
            patch("urllib.request.urlopen", side_effect=endpoint),
            patch("iac_agent.requirements.registry.sleep"),
        ):
            client = RetryingClient(
                JsonClient("test", "first", cache=Path(directory)), ["first", "second"]
            )
            self.assertEqual(
                {},
                client.complete(
                    [{"role": "user", "content": "JSON"}],
                    trial="trial",
                    label="extract",
                ),
            )
            self.assertEqual(["Bearer first", "Bearer second"], seen)
            self.assertEqual(
                [429, None], [row.get("http_status") for row in client.records]
            )
            self.assertEqual([0, 1], [row["key_slot"] for row in client.records])
            self.assertNotIn(
                "Bearer first",
                "".join(path.read_text() for path in Path(directory).glob("*.json")),
            )

    def test_cost_uses_cache_usage_and_never_calls_an_unknown_usage_zero(self):
        prices = {
            "low": {"cache_hit": 1, "input": 2, "output": 3},
            "high": {"cache_hit": 2, "input": 4, "output": 6},
        }
        self.assertIsNone(cost_bounds({}, prices))
        result = cost_bounds(
            {
                "prompt_tokens": 100,
                "prompt_cache_hit_tokens": 40,
                "completion_tokens": 10,
            },
            prices,
        )
        self.assertAlmostEqual(190 / 1_000_000, result["low"])
        self.assertAlmostEqual(380 / 1_000_000, result["high"])
