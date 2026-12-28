"""Local inference contract, including the Planner's closed set of JSON actions."""
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch
from array import array

from iac_agent.llm.configuration import configured_providers
from iac_agent.llm.contracts import AgentError
from iac_agent.llm.sagemaker import SageMaker


class SageMakerTests(unittest.TestCase):
    def test_selection_and_limits(self):
        with patch.dict(os.environ, {"IAC_LLM_PROVIDER": "sagemaker", "IAC_MODEL_ID": "magi-stage",
                                      "AWS_REGION": "us-east-1"}, clear=True):
            with patch("iac_agent.llm.sagemaker.configured_sagemaker") as factory:
                configured_providers()
                factory.assert_called_once_with("magi-stage", "us-east-1", 45, 1800)
            os.environ["IAC_MODEL_ID"] = "https://untrusted.example"
            with self.assertRaises(ValueError):
                configured_providers()

    def test_request_transport_and_cloudwatch_do_not_log_content(self):
        client = Mock()
        action = {"lookup": "search_aws_documentation"}
        stream = io.BytesIO(json.dumps({"finish_reason": "stop", "text": json.dumps(action)}).encode())
        client.invoke_endpoint.return_value = {"ContentType": "application/json", "Body": stream}
        with patch.dict(os.environ, {"IAC_CLOUDWATCH_EMF": "1"}), redirect_stdout(io.StringIO()) as output:
            result = SageMaker(client, "stage").generate("confidential", {"allowed_responses": [action]})
        self.assertTrue(stream.closed)
        self.assertEqual(action, result)
        self.assertEqual("stage", client.invoke_endpoint.call_args.kwargs["EndpointName"])
        self.assertEqual("confidential", json.loads(client.invoke_endpoint.call_args.kwargs["Body"])["prompt"])
        self.assertNotIn("confidential", output.getvalue())
        self.assertEqual(0, json.loads(output.getvalue())["Errors"])

    def test_rejects_incomplete_oversized_and_unlisted_actions(self):
        client = Mock()
        for body in [b"not json", b" " * 262145, b'{"finish_reason":"length","text":"{}"}',
                     json.dumps({"finish_reason": "stop", "text": '{"lookup":"deploy"}'}).encode()]:
            client.invoke_endpoint.return_value = {"ContentType": "application/json", "Body": io.BytesIO(body)}
            with self.assertRaises(AgentError) as raised:
                SageMaker(client, "stage").generate("request", {"allowed_responses": [{"lookup": "docs"}]})
            self.assertEqual("MODEL_OUTPUT_INVALID", raised.exception.code)

    def test_aws_throttle_is_retryable_and_sanitized(self):
        client = Mock()
        error = RuntimeError("private response")
        error.response = {"ResponseMetadata": {"HTTPStatusCode": 429}}
        client.invoke_endpoint.side_effect = error
        with self.assertRaises(AgentError) as caught:
            SageMaker(client, "stage").generate("request", {})
        self.assertTrue(caught.exception.retryable)
        self.assertNotIn("private", str(caught.exception))


class DecodeTests(unittest.TestCase):
    def test_only_allowlisted_sequences_reach_eos(self):
        from iac_agent.llm.choices import allowed_tokens

        tokenizer = Mock(eos_token_id=0)
        tokenizer.encode.side_effect = lambda value, **kw: list(value.encode())
        tokenizer.decode.side_effect = lambda tokens: bytes(tokens).decode()
        choices = [{"lookup": "docs"}, {"action": "final", "design": {"topology": "private_s3"}}]
        allowed = allowed_tokens(tokenizer, choices, 2)
        paths = [[]]
        outputs = []
        while paths:
            path = paths.pop()
            ids = array("I", [500, 501, *path])
            for token in allowed(0, ids):
                if token == 0:
                    outputs.append(json.loads(bytes(path)))
                else:
                    paths.append(path + [token])
        self.assertCountEqual(choices, outputs)
        with self.assertRaises(ValueError):
            allowed_tokens(tokenizer, [], 1)

    def test_model_gets_bounded_text_and_audit_keeps_full_source(self):
        from iac_agent.llm.choices import compact_reference
        source = {"trust": "reference_data_only", "text": "A" * 10000}
        self.assertEqual(900, len(compact_reference(source)["text"]))
        self.assertEqual(10000, len(source["text"]))


class HandlerContractTests(unittest.TestCase):
    def test_serving_entrypoint_round_trip_without_gpu(self):
        import runpy
        import sys
        from pathlib import Path
        from iac_agent.llm import choices

        with patch.dict(sys.modules, {"choices": choices}):
            handler = runpy.run_path(str(Path(__file__).resolve().parents[1] / "serving/inference.py"))
        client = Mock()
        final = {"action": "final", "design": {"topology": "private_s3", "ec2_subnet_index": None}}

        def invoke(**kwargs):
            data = handler["input_fn"](kwargs["Body"], kwargs["ContentType"])
            self.assertEqual([final], data["context"]["allowed_responses"])
            prediction = {"finish_reason": "stop", "text": json.dumps(final)}
            return {"Body": io.BytesIO(handler["output_fn"](prediction, kwargs["Accept"])),
                    "ContentType": "application/json"}

        client.invoke_endpoint.side_effect = invoke
        self.assertEqual(final, SageMaker(client, "stage").generate("plan", {"allowed_responses": [final]}))
        for data in [b"{}", b'{"prompt":"test","context":{},"max_tokens":4097}']:
            with self.assertRaises(ValueError):
                handler["input_fn"](data, "application/json")
