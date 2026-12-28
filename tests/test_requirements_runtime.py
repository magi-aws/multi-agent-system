"""Model requests are independently replicated and secrets never enter resume data."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from iac_agent.requirements.legacy import from_interpretation
from iac_agent.requirements.runtime import JsonClient, baseline_context


class RequirementsRuntimeTests(unittest.TestCase):
    def test_replicates_send_distinct_requests_and_resume_reuses_only_its_own_trial(
        self,
    ):
        requests = []

        def endpoint(request, timeout):
            requests.append(json.loads(request.data))
            return io.BytesIO(
                json.dumps(
                    {
                        "model": "test",
                        "usage": {"prompt_tokens": 10, "completion_tokens": 2},
                        "choices": [
                            {
                                "finish_reason": "stop",
                                "message": {"content": '{"ok":true}'},
                            }
                        ],
                    }
                ).encode()
            )

        with (
            tempfile.TemporaryDirectory() as directory,
            patch("urllib.request.urlopen", side_effect=endpoint),
        ):
            client = JsonClient(
                "test", "never-write-this-secret", cache=Path(directory)
            )
            messages = [{"role": "user", "content": "test JSON"}]
            client.complete(messages, trial="repeat0", label="extract")
            client.complete(messages, trial="repeat1", label="extract")
            client.complete(messages, trial="repeat0", label="extract")
            self.assertEqual(2, len(requests))
            self.assertTrue(client.records[-1]["cache_reused"])
            self.assertFalse(client.records[0]["cache_reused"])
            self.assertNotIn(
                "never-write-this-secret",
                "".join(path.read_text() for path in Path(directory).glob("*.json")),
            )

    def test_context_does_not_include_gold_or_case_identifiers(self):
        context, messages = baseline_context(
            "Tokyo", [{"role": "user", "text": "S3 in Oregon"}]
        )
        self.assertEqual(
            [{"turn": 1, "text": "S3 in Oregon"}, {"turn": 2, "text": "Tokyo"}],
            context["user_turns"],
        )
        self.assertNotIn("gold_spec", context)
        self.assertNotIn("case_id", context)
        self.assertEqual("Tokyo", messages[-1]["text"])

    def test_invalid_legacy_shape_cannot_become_a_passing_empty_spec(self):
        with self.assertRaisesRegex(ValueError, "legacy"):
            from_interpretation({}, [{"role": "user", "text": "Explain something."}])
