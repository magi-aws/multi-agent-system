#!/usr/bin/env python3
"""Compare full vs deterministic catalog inference with one LangSmith trace per case."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from dotenv import dotenv_values, load_dotenv

from iac_agent.budget import Budget, Limits
from iac_agent.evaluation.runner import evaluate, load_cases
from iac_agent.knowledge import configured_knowledge
from iac_agent.llm.configuration import configured_providers
from iac_agent.tracing import client as tracing_client, flush, span, trace_id
from iac_agent.workflow import Workflow

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent


class CountingModel:
    def __init__(self, model):
        self.model = model
        self.name = model.name
        self.model_id = getattr(model, "model_id", self.name)
        self.calls = 0

    def generate(self, prompt, context):
        self.calls += 1
        return self.model.generate(prompt, context)


def load_live_settings():
    load_dotenv(ROOT / ".env", override=False)
    # Runtime app/engine containers receive LangSmith values from their private
    # Compose env files. For this source-level harness, read only tracing settings
    # from those files; model credentials stay in this repository's .env.
    for path in (ROOT / ".env.compose", WORKSPACE / "infra/.env"):
        for key, value in dotenv_values(path).items():
            if key.startswith("LANGSMITH_") and value and key not in os.environ:
                os.environ[key] = value
    os.environ.update({
        "IAC_TRACE_PROVIDER": "langsmith",
        "IAC_TRACING": "1",
        "LANGSMITH_TRACING": "false",
        "IAC_COST_PROVIDER": "disabled",
        "IAC_VALIDATION": "catalog",
    })
    if not os.getenv("LANGSMITH_API_KEY"):
        raise ValueError("LangSmith tracing is enabled but LANGSMITH_API_KEY is not configured.")
    if not (os.getenv("LANGSMITH_AGENT_ID") and os.getenv("LANGSMITH_AGENT_ENVIRONMENT")
            or os.getenv("LANGSMITH_PROJECT")):
        raise ValueError("Configure a LangSmith project or registered agent/environment pair.")


def main(argv=None):
    load_dotenv(ROOT / ".env", override=False)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use the configured model; this may incur API charges.")
    parser.add_argument("--cases", type=Path, default=ROOT / "eval/smoke.json")
    parser.add_argument("--out", type=Path, required=True, help="Write a new report file; existing files are rejected.")
    parser.add_argument("--max-model-calls-per-case", type=int,
                        default=int(os.getenv("IAC_EVAL_MAX_MODEL_CALLS_PER_CASE", "8")))
    parser.add_argument("--max-tool-calls-per-case", type=int,
                        default=int(os.getenv("IAC_EVAL_MAX_TOOL_CALLS_PER_CASE", "12")))
    parser.add_argument("--max-seconds-per-case", type=int,
                        default=int(os.getenv("IAC_EVAL_MAX_SECONDS_PER_CASE", "240")))
    parser.add_argument("--case", action="append", default=[])
    args = parser.parse_args(argv)
    if (not args.live or not 1 <= args.max_model_calls_per_case <= 20
            or not 1 <= args.max_tool_calls_per_case <= 50
            or not 1 <= args.max_seconds_per_case <= 600):
        parser.error("--live and valid per-case model, tool and runtime limits are required.")

    output = args.out.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(output.name + ".partial")
    if output.exists() or partial.exists():
        parser.error("The report or its partial checkpoint already exists; choose a new path.")
    cases = load_cases(args.cases)
    if args.case:
        unknown = set(args.case) - {case["id"] for case in cases}
        if unknown:
            parser.error("Unknown case id.")
        cases = [case for case in cases if case["id"] in set(args.case)]
    load_live_settings()
    # Fail before making any billable model call if OTLP cannot be initialized.
    if tracing_client() is None:
        parser.error("LangSmith tracing did not initialize; no model calls were sent.")
    model, guardrail = configured_providers()
    if model is None:
        parser.error("The configured provider is fixture; select a live provider in .env.")

    counted = CountingModel(model)
    from iac_agent.langsmith_otel import settings as langsmith_settings
    langsmith_settings()

    reports = []
    try:
        for mode in ("full", "catalog_fast"):
            workflow = Workflow(model=counted, guardrail=guardrail, terraform=None,
                validation="catalog", knowledge=configured_knowledge(), llm_call_mode=mode)
            variant = {"mode": mode, "provider": model.name, "cases": []}
            for case in cases:
                calls_before = counted.calls
                started = perf_counter()
                session_id = uuid4().hex
                with Budget(Limits(args.max_model_calls_per_case, args.max_tool_calls_per_case,
                                   args.max_seconds_per_case)).activate():
                    with span("llm-efficiency.case", "agent", input={"case_id": case["id"]},
                              metadata={"experiment": "llm-efficiency", "variant": mode,
                                        "case_id": case["id"],
                                        "dataset_sha256": hashlib.sha256(args.cases.read_bytes()).hexdigest()},
                              session_id=session_id, root=True):
                        trace_identifier = trace_id()
                        report = evaluate([case], workflow)
                outcome = report["cases"][0]
                variant["cases"].append({
                    "id": case["id"], "task": case["task"], "passed": outcome["passed"],
                    "status": outcome["status"], "error_code": outcome["error_code"],
                    "model_calls": counted.calls - calls_before,
                    "session_id": session_id, "otel_trace_id": trace_identifier,
                    "elapsed_ms": round((perf_counter() - started) * 1000, 2),
                })
                partial_data = {
                    "protocol": "magi.llm-call-modes.v1", "status": "running",
                    "provider": model.name,
                    "dataset_sha256": hashlib.sha256(args.cases.read_bytes()).hexdigest(),
                    "case_count": len(cases), "validation": "catalog",
                    "langsmith": "enabled", "variants": [*reports, variant],
                }
                partial.write_text(json.dumps(partial_data, ensure_ascii=False, indent=2) + "\n",
                                   encoding="utf-8")
                flush()
            variant["passed"] = sum(item["passed"] for item in variant["cases"])
            variant["total"] = len(variant["cases"])
            variant["model_calls"] = sum(item["model_calls"] for item in variant["cases"])
            variant["elapsed_ms"] = sum(item["elapsed_ms"] for item in variant["cases"])
            reports.append(variant)
            flush()
    finally:
        flush()

    result = {
        "protocol": "magi.llm-call-modes.v1", "provider": model.name,
        "dataset_sha256": hashlib.sha256(args.cases.read_bytes()).hexdigest(),
        "case_count": len(cases), "validation": "catalog",
        "langsmith": "enabled", "variants": reports,
        "limitations": [
            "Catalog smoke cases measure these fixed workloads, not broader AWS generation quality.",
            "MCP results may vary with endpoint availability; source documents are read-only.",
            "No Terraform plan/apply, AWS resource creation, or pricing calls are performed.",
        ],
    }
    partial.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    partial.replace(output)
    print(json.dumps({"report": str(output), "provider": model.name,
                      "variants": [{"mode": item["mode"], "passed": f'{item["passed"]}/{item["total"]}',
                                    "model_calls": item["model_calls"],
                                    "elapsed_ms": round(item["elapsed_ms"], 2)} for item in reports]},
                     ensure_ascii=False))
    return int(any(item["passed"] != item["total"] for item in reports))


if __name__ == "__main__":
    raise SystemExit(main())
