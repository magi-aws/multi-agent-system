"""Provider wire contracts and failure semantics without live credentials or API charges."""

import io
import json
import unittest
import urllib.error
from unittest.mock import Mock, patch

from iac_agent.providers import AgentError, Bedrock, DeepSeek, Gemini, configured_providers
from iac_agent.workflow import check_input


def response(body):
    return io.BytesIO(json.dumps(body).encode())


def gemini_response(parts=None, finish="STOP"):
    return {"candidates": [{"finishReason": finish, "content": {"parts": parts or [{"text": '{"ok": true}'}]}}]}


class AdapterTests(unittest.TestCase):
    def test_gemini_key_assignment_is_blocked_in_workflow_input(self):
        with self.assertRaises(AgentError) as error:
            check_input("GEMINI_API_KEY=example-secret-value")
        self.assertEqual("INPUT_BLOCKED", error.exception.code)

    def test_gemini_request_and_multipart_json_answer(self):
        body = gemini_response([
            {"thought": True, "text": "internal summary"},
            {"text": '{"region": '}, {"text": '"Tokyo"}'},
        ])
        with patch("urllib.request.urlopen", return_value=response(body)) as call:
            result = Gemini("test-secret", "models/gemini-test", 70, max_tokens=8192).generate(
                "Return JSON", {"request": "Tạo S3"},
            )
        self.assertEqual({"region": "Tokyo"}, result)
        request = call.call_args.args[0]
        self.assertEqual("https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent",
                         request.full_url)
        self.assertEqual("POST", request.method)
        self.assertNotIn("test-secret", request.full_url)
        self.assertEqual("test-secret", request.get_header("X-goog-api-key"))
        self.assertEqual(70, call.call_args.kwargs["timeout"])
        payload = json.loads(request.data)
        self.assertEqual({"parts": [{"text": "Return JSON"}]}, payload["systemInstruction"])
        self.assertEqual({"request": "Tạo S3"}, json.loads(payload["contents"][0]["parts"][0]["text"]))
        self.assertEqual({"responseMimeType": "application/json", "maxOutputTokens": 8192},
                         payload["generationConfig"])

    def test_gemini_cache_usage_is_recorded_for_langsmith(self):
        body = gemini_response()
        body["usageMetadata"] = {"promptTokenCount": 20, "candidatesTokenCount": 4,
                                 "cachedContentTokenCount": 12}
        with patch("urllib.request.urlopen", return_value=response(body)), \
                patch("iac_agent.llm.gemini.record_model_usage") as record:
            Gemini("test-secret", "gemini-test").generate("JSON", {})
        record.assert_called_once_with(input_tokens=20, output_tokens=4, cache_read_tokens=12)

    def test_gemini_rejects_unfinished_or_malformed_answers(self):
        bodies = [
            gemini_response(finish="MAX_TOKENS"), gemini_response(finish="SAFETY"),
            {"candidates": []}, {"candidates": None}, {"promptFeedback": None},
            gemini_response([{"text": ""}]), gemini_response([{"text": "```json\n{}\n```"}]),
            gemini_response([{"text": "[]"}]), gemini_response([{"text": None}]),
            gemini_response([{"thought": True, "text": "{}"}]),
        ]
        for body in bodies:
            with self.subTest(body=body), patch("urllib.request.urlopen", return_value=response(body)):
                with self.assertRaises(AgentError) as error:
                    Gemini("secret", "gemini-test").generate("JSON", {})
                self.assertEqual("MODEL_OUTPUT_INVALID", error.exception.code)

    def test_prompt_block_is_not_retried_as_a_transport_failure(self):
        with patch("urllib.request.urlopen", return_value=response({"promptFeedback": {"blockReason": "SAFETY"}})):
            with self.assertRaises(AgentError) as error:
                Gemini("secret", "gemini-test").generate("JSON", {})
        self.assertEqual("INPUT_BLOCKED", error.exception.code)
        self.assertFalse(error.exception.retryable)

    def test_model_identifier_cannot_change_endpoint(self):
        for identifier in ("", "../x", "x?key=secret", "https://example.com", "models/a/b"):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                Gemini("secret", identifier)

    def test_http_errors_have_consistent_retry_policy_and_hide_secrets(self):
        adapters = [DeepSeek("test-secret", "test-model"), Gemini("test-secret", "gemini-test")]
        for adapter in adapters:
            for status in (400, 401, 403, 408, 429, 500, 503):
                failure = urllib.error.HTTPError(adapter.endpoint, status, "test-secret", {},
                                                io.BytesIO(b"test-secret"))
                with self.subTest(adapter=adapter.name, status=status), patch("urllib.request.urlopen", side_effect=failure):
                    with self.assertRaises(AgentError) as error:
                        adapter.generate("JSON", {})
                    self.assertEqual("MODEL_UNAVAILABLE", error.exception.code)
                    self.assertEqual(status in (408, 429) or status >= 500, error.exception.retryable)
                    self.assertNotIn("test-secret", str(error.exception))

    def test_network_timeout_and_invalid_envelope_are_distinct(self):
        for adapter in (DeepSeek("secret", "test-model"), Gemini("secret", "gemini-test")):
            with self.subTest(adapter=adapter.name), patch("urllib.request.urlopen", side_effect=TimeoutError("secret")):
                with self.assertRaises(AgentError) as error:
                    adapter.generate("JSON", {})
                self.assertEqual("MODEL_UNAVAILABLE", error.exception.code)
                self.assertTrue(error.exception.retryable)
                self.assertNotIn("secret", str(error.exception))
            for body in (b"not JSON", b"[]", b"null"):
                with self.subTest(adapter=adapter.name, body=body), patch("urllib.request.urlopen", return_value=io.BytesIO(body)):
                    with self.assertRaises(AgentError) as error:
                        adapter.generate("JSON", {})
                    self.assertEqual("MODEL_OUTPUT_INVALID", error.exception.code)
                    self.assertFalse(error.exception.retryable)

    def test_deepseek_rejects_truncation_empty_json_and_wrong_shape(self):
        for finish, content in (("length", "{}"), ("stop", "   "), ("stop", "[]"), ("stop", None)):
            body = {"choices": [{"finish_reason": finish, "message": {"content": content}}]}
            with self.subTest(finish=finish, content=content), patch("urllib.request.urlopen", return_value=response(body)):
                with self.assertRaises(AgentError) as error:
                    DeepSeek("secret", "test-model").generate("JSON", {})
                self.assertEqual("MODEL_OUTPUT_INVALID", error.exception.code)

    def test_deepseek_cache_usage_is_recorded_for_langsmith(self):
        body = {
            "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 12,
                      "prompt_cache_hit_tokens": 64, "prompt_cache_miss_tokens": 36},
        }
        with patch("urllib.request.urlopen", return_value=response(body)), \
                patch("iac_agent.llm.openai_compatible.record_model_usage") as record:
            DeepSeek("test-secret", "test-model").generate("JSON", {})
        record.assert_called_once_with(input_tokens=100, output_tokens=12,
                                       cache_read_tokens=64, cache_miss_tokens=36)


class ConfigurationTests(unittest.TestCase):
    def test_fixture_has_no_model_and_does_not_create_clients(self):
        with patch.dict("os.environ", {}, clear=True), patch("urllib.request.urlopen") as call:
            self.assertEqual((None, None), configured_providers())
        call.assert_not_called()

    def test_gemini_configuration_is_lazy_and_requires_explicit_model(self):
        settings = {"IAC_LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "secret", "IAC_MODEL_ID": "gemini-test",
                    "IAC_MODEL_TIMEOUT": "90", "IAC_MODEL_MAX_TOKENS": "8192"}
        with patch.dict("os.environ", settings, clear=True), patch("urllib.request.urlopen") as call:
            model, guardrail = configured_providers()
        self.assertIsInstance(model, Gemini)
        self.assertEqual("gemini:gemini-test", model.name)
        self.assertEqual(90, model.timeout)
        self.assertEqual(8192, model.max_tokens)
        self.assertIsNone(guardrail)
        call.assert_not_called()
        for missing in ("GEMINI_API_KEY", "IAC_MODEL_ID"):
            incomplete = {key: value for key, value in settings.items() if key != missing}
            with self.subTest(missing=missing), patch.dict("os.environ", incomplete, clear=True):
                with self.assertRaisesRegex(ValueError, missing):
                    configured_providers()

    def test_token_budget_applies_to_all_model_adapters(self):
        for provider in ("deepseek", "openai-compatible", "bedrock"):
            settings = {"IAC_LLM_PROVIDER": provider, "DEEPSEEK_API_KEY": "secret",
                        "IAC_LLM_BASE_URL": "https://example.com/v1", "IAC_MODEL_ID": "test-model",
                        "IAC_MODEL_MAX_TOKENS": "8192"}
            client = Mock()
            with self.subTest(provider=provider), patch.dict("os.environ", settings, clear=True), \
                    patch("iac_agent.llm.configuration.bedrock_client", return_value=client):
                model, _ = configured_providers()
            self.assertEqual(8192, model.max_tokens)
            if isinstance(model, Bedrock):
                client.converse.return_value = {"stopReason": "end_turn", "usage": {
                    "inputTokens": 20, "outputTokens": 4, "cacheReadInputTokens": 12,
                    "cacheWriteInputTokens": 2}, "output": {"message": {"content": [{"text": "{}"}]}}}
                with patch("iac_agent.llm.bedrock.record_model_usage") as record:
                    model.generate("JSON", {})
                record.assert_called_once_with(input_tokens=20, output_tokens=4,
                                               cache_read_tokens=12, cache_write_tokens=2)
                self.assertEqual({"maxTokens": 8192}, client.converse.call_args.kwargs["inferenceConfig"])
            else:
                body = {"choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]}
                with patch("urllib.request.urlopen", return_value=response(body)) as call:
                    model.generate("JSON", {})
                self.assertEqual(8192, json.loads(call.call_args.args[0].data)["max_tokens"])

    def test_invalid_configuration_fails_before_any_request(self):
        cases = [
            {"IAC_LLM_PROVIDER": "typo"},
            {"IAC_MODEL_TIMEOUT": "0"}, {"IAC_MODEL_TIMEOUT": "181"},
            {"IAC_MODEL_MAX_TOKENS": "0"}, {"IAC_MODEL_MAX_TOKENS": "-1"},
            {"IAC_MODEL_MAX_TOKENS": "oops"},
            {"IAC_LLM_PROVIDER": "deepseek"},
            {"IAC_BEDROCK_GUARDRAIL_ID": "id"},
        ]
        for settings in cases:
            with self.subTest(settings=settings), patch.dict("os.environ", settings, clear=True), \
                    patch("urllib.request.urlopen") as call:
                with self.assertRaises(ValueError):
                    configured_providers()
                call.assert_not_called()

    def test_guardrail_can_be_used_with_gemini(self):
        settings = {"IAC_LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "secret", "IAC_MODEL_ID": "gemini-test",
                    "IAC_BEDROCK_GUARDRAIL_ID": "guard", "IAC_BEDROCK_GUARDRAIL_VERSION": "1"}
        with patch.dict("os.environ", settings, clear=True), \
                patch("iac_agent.llm.configuration.bedrock_client", return_value=Mock()) as client:
            model, guardrail = configured_providers()
        self.assertIsInstance(model, Gemini)
        self.assertEqual("guard", guardrail.identifier)
        client.assert_called_once_with(None, 45)

    def test_intake_role_can_select_an_independent_smaller_model(self):
        settings = {"IAC_LLM_PROVIDER": "deepseek", "DEEPSEEK_API_KEY": "generation-secret",
                    "IAC_MODEL_ID": "generation-model", "IAC_INTAKE_MODEL_ID": "intake-model",
                    "IAC_INTAKE_DEEPSEEK_API_KEY": "intake-secret"}
        with patch.dict("os.environ", settings, clear=True):
            generation, _ = configured_providers()
            intake, _ = configured_providers(role="intake")
        self.assertEqual("deepseek:generation-model", generation.name)
        self.assertEqual("deepseek:intake-model", intake.name)
        self.assertEqual("Bearer generation-secret", generation.headers["Authorization"])
        self.assertEqual("Bearer intake-secret", intake.headers["Authorization"])


if __name__ == "__main__":
    unittest.main()
