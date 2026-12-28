"""Strategy boundaries isolate user input, roles, samples and oracle-free extraction."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from iac_agent import catalog
from iac_agent.requirements.contract import empty_spec, validate_spec
from iac_agent.requirements.methods import METHODS
from iac_agent.requirements.methods.common import PROMPTS, Context


class Client:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def complete(self, messages, **options):
        self.calls.append((messages, options))
        return deepcopy(self.responses.pop(0))


class RequirementsMethodTests(unittest.TestCase):
    def spec(self):
        value = empty_spec()
        value["services"] = ["s3"]
        value["region"] = "eu-west-1"
        value["evidence"] = {"services.s3": ["S3"], "region": ["Ireland"]}
        return value

    def context(self, client, method):
        return Context(
            {"user_prompt": "S3 in Ireland", "history": []},
            {role: client for role in ("extractor", "critic", "synthesizer")},
            "independent-trial",
            method,
        )

    def test_all_canonical_strategies_execute_without_fixture_or_evaluation_inputs(
        self,
    ):
        spec = self.spec()
        responses = {
            "structured": [spec],
            "fewshot": [spec],
            "format_instruction": [spec],
            "fewshot_format": [spec],
            "gap_clarification": [spec, {"questions": [], "conflicts": []}],
            "decomposed": [spec, {"issues": []}, spec],
            "reflection": [
                spec,
                {"spec": spec, "unsupported_fields": [], "issues": []},
            ],
            "self_consistency": [spec, spec, spec],
        }
        with patch.object(
            catalog, "fixture_intake", side_effect=AssertionError("No fixture oracle")
        ):
            for method, outputs in responses.items():
                with self.subTest(method=method):
                    client = Client(*outputs)
                    result = METHODS[method](self.context(client, method))
                    validate_spec(result)
                    self.assertEqual(["s3"], result["services"])
                    self.assertEqual(len(outputs), len(client.calls))
                    for messages, _ in client.calls:
                        self.assertNotIn("gold_spec", messages[-1]["content"])

    def test_mapping_instruction_changes_messages_not_provider_parameters(self):
        client = Client(self.spec())
        METHODS["format_instruction"](self.context(client, "format_instruction"))
        messages, options = client.calls[0]
        self.assertIn("constraints.output_format", messages[0]["content"])
        self.assertNotIn("instruction_suffix", options)

    def test_critic_and_synthesizer_can_use_distinct_role_clients(self):
        spec = self.spec()
        extractor, critic, synthesizer = (
            Client(spec),
            Client({"issues": []}),
            Client(spec),
        )
        context = Context(
            {"user_prompt": "S3 in Ireland", "history": []},
            {"extractor": extractor, "critic": critic, "synthesizer": synthesizer},
            "trial",
            "decomposed",
        )
        METHODS["decomposed"](context)
        self.assertEqual(
            (1, 1, 1),
            tuple(len(client.calls) for client in (extractor, critic, synthesizer)),
        )
        self.assertIn("original", critic.calls[0][0][0]["content"])

    def test_self_consistency_votes_values_and_records_disagreement(self):
        correct = self.spec()
        wrong = deepcopy(correct)
        wrong["region"] = "ap-southeast-1"
        client = Client(wrong, correct, correct)
        context = self.context(client, "self_consistency")
        result = METHODS["self_consistency"](context)
        self.assertEqual("eu-west-1", result["region"])
        self.assertEqual(
            "region", context.diagnostics["sample_disagreements"][0]["field"]
        )
        self.assertTrue(
            all(options["temperature"] == 0.7 for _, options in client.calls)
        )

    def test_demonstrations_are_valid_and_not_copied_from_dataset(self):
        examples = json.loads((PROMPTS / "examples-v1.json").read_text())
        root = Path(__file__).resolve().parents[1]
        prompts = {
            row["user_prompt"]
            for row in json.loads((root / "eval/requirements/cases.json").read_text())[
                "cases"
            ]
        }
        for example in examples:
            validate_spec(example["output"])
            self.assertNotIn(example["input"]["user_prompt"], prompts)

    def test_structured_rejects_extra_properties_instead_of_silently_dropping_them(
        self,
    ):
        with self.assertRaises(ValueError):
            METHODS["structured"](
                self.context(Client({"made_up": "field"}), "structured")
            )
