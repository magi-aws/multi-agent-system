import unittest

from iac_agent.agent_loop import Tool, ToolRegistry, run_tool_loop
from iac_agent.llm.contracts import AgentError


class AgentLoopTests(unittest.TestCase):
    def test_tool_result_returns_to_model_before_final_value(self):
        seen = []
        actions = iter([
            {"action": "call_tool", "tool": "docs", "arguments": {}},
            {"action": "final", "design": {"ok": True}},
        ])
        registry = ToolRegistry([Tool("docs", "Read public docs", lambda _args: {"text": "reference"})])

        def generate(_prompt, context, validate):
            seen.append(context)
            return validate(next(actions))

        value, trace = run_tool_loop(generate, "plan", {}, registry,
                                     lambda design: design, max_calls=1)

        self.assertEqual({"ok": True}, value)
        self.assertEqual("reference", seen[1]["tool_results"][0]["result"]["text"])
        self.assertEqual([{"name": "docs", "status": "ok"}], trace["calls"])

    def test_lookup_choices_are_bounded_and_never_accept_model_parameters(self):
        registry = ToolRegistry([Tool("docs", "Public docs", lambda args: {"received": args})])
        design = {"topology": "private_s3", "ec2_subnet_index": None}
        contexts = []

        def select_first(_prompt, context, validate):
            contexts.append(context)
            return validate(context["allowed_responses"][0])

        value, trace = run_tool_loop(select_first, "plan", {"allowed_design": design}, registry, lambda d: d)
        self.assertEqual(design, value)
        self.assertEqual([{"name": "docs", "status": "ok"}], trace["calls"])
        self.assertEqual([], contexts[0]["tool_results"])
        self.assertEqual([], contexts[1]["available_tools"])
        self.assertEqual({"received": {}}, contexts[1]["tool_results"][0]["result"])
        self.assertEqual([{"action": "final", "design": design}], contexts[1]["allowed_responses"])

    def test_unavailable_tools_and_arguments_are_rejected_before_handler(self):
        invoked = []
        registry = ToolRegistry([Tool("docs", "Read public docs", lambda args: invoked.append(args))])
        for action in [
            {"lookup": "aws_apply"},
            {"lookup": "docs", "arguments": {"query": "sensitive input"}},
            {"action": "call_tool", "tool": "aws_apply", "arguments": {}},
            {"action": "call_tool", "tool": "docs", "arguments": {"query": "sensitive input"}},
        ]:
            def generate(_prompt, _context, validate, action=action):
                return validate(action)
            with self.subTest(action=action), self.assertRaises(AgentError):
                run_tool_loop(generate, "plan", {}, registry, lambda value: value, max_calls=1)
        self.assertEqual([], invoked)

    def test_repeated_call_and_call_limit_are_blocked(self):
        registry = ToolRegistry([
            Tool("docs", "Read public docs", lambda _args: {"text": "ok"}),
            Tool("other", "Read another public source", lambda _args: {"text": "ok"}),
        ])
        for actions, max_calls in [
            ([{"action": "call_tool", "tool": "docs", "arguments": {}},
              {"action": "call_tool", "tool": "docs", "arguments": {}}], 2),
            ([{"action": "call_tool", "tool": "docs", "arguments": {}},
              {"action": "call_tool", "tool": "other", "arguments": {}}], 1),
        ]:
            answers = iter(actions)
            def generate(_prompt, _context, validate):
                return validate(next(answers))
            with self.subTest(actions=actions), self.assertRaises(AgentError):
                run_tool_loop(generate, "plan", {}, registry, lambda value: value,
                              max_calls=max_calls)


if __name__ == "__main__":
    unittest.main()
