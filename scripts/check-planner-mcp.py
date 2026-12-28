"""Test the real AWS Knowledge MCP transport with a scripted Planner and a synthetic S3 request."""
import json
import os

os.environ.update(PYTHON_DOTENV_DISABLED="1", IAC_TRACING="0", IAC_TRACE_PROVIDER="disabled",
                  LANGSMITH_TRACING="false", IAC_LANGFUSE="0")

from iac_agent.catalog import fixture_intake, parse_intake, ready
from iac_agent.knowledge import KnowledgeService
from iac_agent.knowledge.client import McpEndpoint
from iac_agent.terraform import bindings_for, design_for, sha256
from iac_agent.workflow import Workflow

REQUEST = "Create a private S3 bucket with versioning in Tokyo."
TOOL = "search_aws_documentation"


class ScriptedModel:
    name = "scripted"
    received = False

    def generate(self, prompt, context):
        intake = fixture_intake(REQUEST, [])
        spec, _, _ = ready(*parse_intake(intake))
        if "available_tools" in context:
            if not context["tool_results"]:
                if [tool["name"] for tool in context["available_tools"]] != [TOOL]:
                    raise RuntimeError("Unexpected tools exposed to the Planner")
                return {"lookup": TOOL}
            if context["available_tools"]:
                raise RuntimeError("A previously used lookup is still available")
            result = context["tool_results"][0]
            if result["status"] != "ok":
                raise RuntimeError(result["result"]["error"])
            reference = result["result"]
            self.received = (result["tool"] == TOOL and reference["source"] == "aws-knowledge"
                             and reference["trust"] == "reference_data_only"
                             and "s3" in reference["text"].lower())
            return {"action": "final", "design": design_for(spec)}
        if "binding_example" in context:
            return bindings_for(spec)
        return intake


def main():
    client = McpEndpoint("aws-knowledge", "https://knowledge-mcp.global.api.aws")
    model = ScriptedModel()
    workflow = Workflow(model=model, knowledge=KnowledgeService({"aws-knowledge": client}),
                        intake_mode="legacy", llm_call_mode="full")
    result = workflow.run(REQUEST, [], lambda *_: None)
    if result["status"] != "SUCCEEDED" or not model.received:
        raise SystemExit("Planner did not receive an S3 reference from AWS Knowledge MCP")
    files = result["files"]
    knowledge = json.loads(files["knowledge.json"])
    manifest = json.loads(files["manifest.json"])
    if (knowledge["tool_calls"] != [{"name": TOOL, "status": "ok"}] or knowledge["errors"]
            or manifest["artifacts"]["knowledge.json"]["sha256"] != sha256(files["knowledge.json"])):
        raise SystemExit("Missing or inconsistent tool evidence in bundle")
    print(json.dumps({"model": model.name, "transport": "live", "status": result["status"],
                      "calls": knowledge["tool_calls"], "reference_received": model.received,
                      "manifest_verified": True}))


if __name__ == "__main__":
    main()
