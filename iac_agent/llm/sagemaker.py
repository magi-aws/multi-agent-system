"""AWS SageMaker Runtime adapter for the MAGI JSON inference handler."""
import json
import os
import re
from time import monotonic, time

from .contracts import AgentError, decode_object
from ..tracing import observe, record_model_usage


def configured_sagemaker(endpoint, region, timeout, max_tokens):
    if not endpoint or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", endpoint):
        raise ValueError("IAC_MODEL_ID must be a SageMaker endpoint name.")
    if not region or not re.fullmatch(r"[a-z]{2}(-[a-z]+)+-[0-9]+", region):
        raise ValueError("Set AWS_REGION for SageMaker.")
    if not 1 <= max_tokens <= 4096:
        raise ValueError("IAC_MODEL_MAX_TOKENS must be between 1 and 4096.")
    try:
        import boto3
        from botocore.config import Config
    except ImportError:
        raise ValueError("Install the sagemaker extra to use SageMaker.") from None
    client = boto3.client("sagemaker-runtime", region_name=region,
                          config=Config(connect_timeout=4, read_timeout=min(timeout, 70),
                                        retries={"total_max_attempts": 1}))
    return SageMaker(client, endpoint, max_tokens)


class SageMaker:
    def __init__(self, client, endpoint, max_tokens=1800):
        self.client, self.endpoint, self.max_tokens = client, endpoint, max_tokens
        self.name = "sagemaker:" + endpoint

    @observe("model.generate", "generation")
    def generate(self, prompt, context):
        start = monotonic()
        failure = 1
        try:
            value = self._invoke(prompt, context)
            failure = 0
            return value
        finally:
            if os.getenv("IAC_CLOUDWATCH_EMF") == "1":
                print(json.dumps({"_aws": {"Timestamp": int(time() * 1000), "CloudWatchMetrics": [
                    {"Namespace": "MAGI/Inference", "Dimensions": [["EndpointName"]], "Metrics": [
                        {"Name": "Latency", "Unit": "Milliseconds"}, {"Name": "Errors", "Unit": "Count"},
                        {"Name": "Calls", "Unit": "Count"}]}]},
                    "EndpointName": self.endpoint, "Latency": round((monotonic() - start) * 1000),
                    "Errors": failure, "Calls": 1}), flush=True)

    def _invoke(self, prompt, context):
        body = json.dumps({"prompt": prompt, "context": context, "max_tokens": self.max_tokens},
                          ensure_ascii=False, allow_nan=False).encode()
        if len(body) > 1024 * 1024:
            raise AgentError("MODEL_INPUT_TOO_LARGE", "Model request exceeded the input limit.")
        try:
            response = self.client.invoke_endpoint(EndpointName=self.endpoint, Body=body,
                                                   ContentType="application/json", Accept="application/json")
            stream = response["Body"]
            try:
                data = stream.read(262145)
            finally:
                stream.close()
        except Exception as error:
            status = getattr(error, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode")
            retry = status in (408, 429, 500, 502, 503, 504) or type(error).__name__ in {
                "ConnectTimeoutError", "ReadTimeoutError", "EndpointConnectionError", "ConnectionClosedError"}
            raise AgentError("MODEL_UNAVAILABLE", "SageMaker invocation failed.", retryable=retry) from None
        try:
            if len(data) > 262144 or response.get("ContentType", "").split(";")[0] != "application/json":
                raise ValueError
            result = json.loads(data)
            if result["finish_reason"] != "stop" or not isinstance(result["text"], str):
                raise ValueError
            usage = result.get("usage", {})
            if not isinstance(usage, dict):
                raise ValueError
            record_model_usage(input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"))
            value = decode_object(result["text"])
            choices = context.get("allowed_responses")
            if choices is not None and not any(json.dumps(value, sort_keys=True) == json.dumps(item, sort_keys=True)
                                               for item in choices):
                raise ValueError
            return value
        except (ValueError, KeyError, TypeError, RecursionError):
            raise AgentError("MODEL_OUTPUT_INVALID", "SageMaker returned invalid or incomplete JSON.") from None
