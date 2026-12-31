"""Small, bounded JSON action loop for agents with explicitly registered tools."""

from dataclasses import dataclass
from typing import Callable

from . import activity
from .llm.contracts import AgentError
from .llm.choices import compact_reference


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    handler: Callable[[dict], dict]


class ToolRegistry:
    def __init__(self, tools=()):
        tools = tuple(tools)
        self._tools = {tool.name: tool for tool in tools}
        if len(self._tools) != len(tools):
            raise ValueError("Tool names must be unique.")

    def definitions(self):
        return [{"name": tool.name, "description": tool.description,
                 "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}}
                for tool in self._tools.values()]

    def invoke(self, name, arguments):
        tool = self._tools.get(name)
        if tool is None or arguments != {}:
            raise AgentError("TOOL_NOT_ALLOWED", "Agent requested a tool or arguments that are not allowed.")
        return tool.handler(arguments)


def run_tool_loop(generate, prompt, context, registry, validate_final, *, max_calls=2):
    """Run model actions until it returns a validated final value or hits its call cap."""
    if max_calls < 0:
        raise ValueError("max_calls cannot be negative.")
    results = []
    calls = []
    available = registry.definitions()
    seen = set()

    def validate_action(value):
        if not isinstance(value, dict):
            raise AgentError("MODEL_OUTPUT_INVALID", "Agent action must be a JSON object.")
        # A model can select a named lookup, but only the registry constructs its inputs.
        if "lookup" in value:
            if set(value) != {"lookup"}:
                raise AgentError("TOOL_ARGUMENTS_INVALID", "Lookup accepts only a registered tool name.")
            value = {"action": "call_tool", "tool": value["lookup"], "arguments": {}}
        # Keep compatibility with models/adapters that return the pre-loop design shape.
        if "action" not in value:
            return {"action": "final", "design": validate_final(value), "legacy": True}
        if value.get("action") == "final" and set(value) == {"action", "design"}:
            return {"action": "final", "design": validate_final(value["design"])}
        if value.get("action") == "call_tool" and set(value) == {"action", "tool", "arguments"}:
            name = value["tool"]
            if not isinstance(name, str) or name not in {tool["name"] for tool in available}:
                raise AgentError("TOOL_NOT_ALLOWED", "Agent requested a tool that is not available.")
            if value["arguments"] != {}:
                raise AgentError("TOOL_ARGUMENTS_INVALID", "This tool accepts no model-supplied arguments.")
            if name in seen:
                raise AgentError("TOOL_ALREADY_CALLED", "Agent already called this tool in this planning step.")
            if len(calls) >= max_calls:
                raise AgentError("TOOL_LOOP_LIMIT", "Agent reached the planning tool-call limit.")
            return value
        raise AgentError("MODEL_OUTPUT_INVALID", "Agent must return a tool call or a final design.")

    while True:
        remaining = [tool for tool in available if tool["name"] not in seen and len(calls) < max_calls]
        references = [{**row, "result": compact_reference(row["result"])} for row in results]
        values = {**context, "available_tools": remaining, "tool_results": references}
        if "allowed_design" in context:
            values["allowed_responses"] = [
                *({"lookup": tool["name"]} for tool in remaining),
                {"action": "final", "design": context["allowed_design"]},
            ]
        action = generate(prompt, values, validate_action)
        if action["action"] == "final":
            return action["design"], {"calls": calls, "results": results}
        name = action["tool"]
        seen.add(name)
        try:
            with activity.step("Planner", "tool", name):
                result = registry.invoke(name, action["arguments"])
            status = "ok"
        except AgentError as error:
            result = {"error": error.code}
            status = "error"
        calls.append({"name": name, "status": status})
        results.append({"tool": name, "status": status, "result": result})
