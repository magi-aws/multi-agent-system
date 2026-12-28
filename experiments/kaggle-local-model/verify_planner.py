"""Replay Kaggle decisions against the local Planner tool policy and design validator."""
import argparse
import json
from pathlib import Path

from iac_agent.agent_loop import run_tool_loop
from iac_agent.knowledge import KnowledgeService
from iac_agent.knowledge.client import KnowledgeError
from iac_agent.llm.contracts import AgentError, decode_object
from iac_agent.terraform import validate_design
from iac_agent.workflow import PLAN_TOOL_PROMPT
from prepare_planner import cases


class RecordedEndpoint:
    def __init__(self, status):
        self.status = status

    def request(self, operation, arguments):
        if operation != "search_documentation" or self.status not in {"ok", "error"}:
            raise ValueError("Replay is inconsistent with the recorded MCP call")
        if self.status == "error":
            raise KnowledgeError()
        return {"text": "Recorded AWS Knowledge lookup succeeded"}


def replay(row, context):
    spec = context["requirements"]
    service = KnowledgeService({"aws-knowledge": RecordedEndpoint(row["mcp"])})
    outputs = iter(row["outputs"])

    def generate(_prompt, _values, validate):
        raw = next(outputs, None)
        if not isinstance(raw, str):
            raise ValueError("Missing model output")
        return validate(decode_object(raw))

    def final(value):
        if not isinstance(value, dict):
            raise AgentError("MODEL_OUTPUT_INVALID", "Expected design object")
        validate_design(value, spec)
        return value

    try:
        _, trace = run_tool_loop(generate, PLAN_TOOL_PROMPT, context, service.planner_tools(spec), final)
    except AgentError as error:
        return error.code
    expected = [{"name": "search_aws_documentation", "status": row["mcp"]}] if row["selected"] else []
    if trace["calls"] != expected or next(outputs, None) is not None or (not expected and row["mcp"] != "skipped"):
        raise ValueError("Transcript does not match tool evidence")
    return "valid_design"


def verify(report):
    contexts = cases()
    expected = {(variant, key) for key in contexts for variant in ("baseline", "explicit")}
    rows = []
    for row in report["cases"]:
        key = (row["variant"], row["case"])
        if key not in expected:
            raise ValueError("Unexpected or duplicate case")
        expected.remove(key)
        status = replay(row, contexts[row["case"]])
        rows.append(dict(variant=key[0], case=key[1], selected=row["selected"], mcp=row["mcp"], local=status))
    if expected:
        raise ValueError("Incomplete Kaggle report")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    for row in verify(json.loads(args.report.read_text())):
        print(json.dumps(row))
