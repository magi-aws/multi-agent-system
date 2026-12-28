"""Run a bounded local Transformers model through the real MAGI engine on Kaggle."""
import argparse
import atexit
from collections import Counter, defaultdict
import csv
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import statistics
import sys
from time import perf_counter
import traceback


def save_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def verify_inputs(root):
    manifest = json.loads((root / "selection-manifest.json").read_text())
    for name, key in (("magi-engine.zip", "bundle_sha256"), ("cases.json", "cases_sha256"),
                      ("run.py", "runner_sha256"), ("system-1000.json", "source_dataset_sha256")):
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != manifest[key]:
            raise ValueError(f"Input checksum mismatch: {name}")
    for name, expected in manifest.get("helper_hashes", {}).items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Helper checksum mismatch: {name}")
    return manifest


def stage_summary(calls):
    stages = defaultdict(list)
    for row in calls:
        stages[row["stage"]].append(row)
    return {stage: {"calls": len(rows),
        "elapsed_seconds": round(sum(row["elapsed_seconds"] for row in rows), 3),
        "input_tokens": sum(row.get("input_tokens", 0) for row in rows),
        "output_tokens": sum(row.get("output_tokens", 0) for row in rows),
        "json_errors": sum(row["status"] == "invalid_json" for row in rows),
        "truncated": sum(row.get("truncated", False) for row in rows)}
        for stage, rows in stages.items()}


def model_summary(calls):
    groups = defaultdict(list)
    for row in calls:
        groups[(row.get("role", "unknown"), row.get("model", "unknown"))].append(row)
    return {f"{role}:{model}": {"role": role, "model": model, "calls": len(rows),
        "elapsed_seconds": round(sum(row["elapsed_seconds"] for row in rows), 3),
        "input_tokens": sum(row.get("input_tokens", 0) for row in rows),
        "output_tokens": sum(row.get("output_tokens", 0) for row in rows),
        "json_errors": sum(row["status"] == "invalid_json" for row in rows),
        "truncated": sum(row.get("truncated", False) for row in rows)}
        for (role, model), rows in groups.items()}


class TransformersJSONModel:
    def __init__(self, model_id, output, *, max_new_tokens=512, device_index=0, revision=None,
                 context_limit=4096, role="generation", shared_calls=None):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        if not torch.cuda.is_available():
            raise RuntimeError("Kaggle did not provide a CUDA GPU; no slow CPU fallback was started.")
        self.torch, self.output = torch, output
        self.model_id = model_id
        torch.cuda.set_device(device_index)
        self.name = "transformers-local:" + model_id
        self.role = role
        self.max_new_tokens = max_new_tokens
        self.context_limit, self.messages_override = context_limit, None
        self.calls = shared_calls if shared_calls is not None else []
        self.stage, self.case_id, self.mode = "UNSET", None, None
        self.harness, self.enforcer, self.active_schema = "baseline", None, None
        self.tokenizer = AutoTokenizer.from_pretrained(model_id, revision=revision, trust_remote_code=False)
        self.model = AutoModelForCausalLM.from_pretrained(model_id, torch_dtype=torch.float16,
            device_map={"": device_index}, revision=revision, trust_remote_code=False, attn_implementation="sdpa")
        self.model.eval()
        self.revision = getattr(self.model.config, "_commit_hash", None)

    def generate(self, prompt, context):
        from iac_agent.llm.contracts import AgentError, decode_object
        from iac_agent.budget import timeout
        from iac_agent.tracing import record_model_usage, trace_id, current_update
        record = {"case_id": self.case_id, "mode": self.mode, "stage": self.stage,
                  "role": "intake" if self.stage == "REQUIREMENTS" else self.role, "model": self.model_id,
                  "call": len(self.calls) + 1, "status": "error", "trace_id": trace_id()}
        started = perf_counter()
        try:
            from prompting import chat_messages
            from harness import uses_constraints
            messages = self.messages_override or chat_messages(prompt, context, self.harness)
            record['messages'] = messages
            inputs = self.tokenizer.apply_chat_template(messages,
                add_generation_prompt=True, tokenize=True, return_dict=True, return_tensors="pt")
            inputs = inputs.to(self.model.device)
            record["input_tokens"] = inputs["input_ids"].shape[-1]
            record["harness"] = self.harness
            generation_options = {}
            if uses_constraints(self.harness):
                if self.enforcer is None or self.active_schema is None:
                    raise RuntimeError("Constrained decoding was requested but not initialized")
                generation_options['prefix_allowed_tokens_fn'] = self.enforcer.prefix(self.active_schema)
            if record["input_tokens"] + self.max_new_tokens > self.context_limit:
                raise AgentError("LOCAL_CONTEXT_LIMIT", "Input exceeded the pilot context cap; it was not truncated.")
            with self.torch.inference_mode():
                generated = self.model.generate(**inputs, max_new_tokens=self.max_new_tokens,
                    do_sample=False, use_cache=True, max_time=timeout(60),
                    pad_token_id=self.tokenizer.eos_token_id, **generation_options)
            tokens = generated[0, record["input_tokens"]:]
            text = self.tokenizer.decode(tokens, skip_special_tokens=True)
            record.update(output_tokens=len(tokens), output=text[:8000],
                          truncated=len(tokens) >= self.max_new_tokens)
            record_model_usage(input_tokens=record["input_tokens"], output_tokens=len(tokens))
            current_update(output={'raw_completion': text},
                metadata={"case_id": self.case_id, "mode": self.mode, "stage": self.stage,
                "call_index": record['call'], "decoding": "greedy", "device": str(self.model.device)})
            eos = self.model.generation_config.eos_token_id
            eos = [eos] if isinstance(eos, int) else eos or []
            if not len(tokens) or int(tokens[-1]) not in eos:
                record["status"] = "incomplete"
                raise AgentError("MODEL_OUTPUT_INVALID", "Local model output did not terminate with EOS.")
            try:
                value = decode_object(text)
            except AgentError:
                record["status"] = "invalid_json"
                raise
            record["status"] = "ok"
            return value
        finally:
            record["elapsed_seconds"] = round(perf_counter() - started, 4)
            self.calls.append(record)
            with (self.output / "model-calls.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")


class ObservedWorkflow:
    def __init__(self, workflow, model, intake_model, output, case_id):
        self.workflow, self.model, self.intake_model, self.output, self.case_id = workflow, model, intake_model, output, case_id
        self.provider, self.validation = workflow.provider, workflow.validation
        self.events = []

    def run(self, request, answers, update):
        from iac_agent.budget import Budget, Limits
        def progress(stage, details=None):
            self.model.stage = stage
            self.intake_model.stage = stage
            self.events.append({"stage": stage, "at_seconds": round(perf_counter() - started, 4)})
            update(stage, details)
        budget = Budget(Limits(model_calls=8, tool_calls=4, seconds=120))
        started = perf_counter()
        self.model.stage = "REQUIREMENTS"
        try:
            with budget.activate():
                result = self.workflow.run(request, answers, progress)
            folder = self.output / "artifacts" / self.model.mode / self.case_id
            folder.mkdir(parents=True, exist_ok=True)
            for name, content in result.get("files", {}).items():
                if Path(name).name != name:
                    raise ValueError("Unexpected artifact path")
                (folder / name).write_text(content, encoding="utf-8")
            save_json(folder / "result.json", {key: value for key, value in result.items() if key != "files"})
            return result
        finally:
            self.budget = budget.snapshot()


def summarize(mode, outcomes, calls, planned):
    passed = sum(row["passed"] for row in outcomes)
    model_cases = [row for row in outcomes if row["task"] != "inspect"]
    result = {"mode": mode, "total": len(outcomes), "planned": planned,
        "complete": len(outcomes) == planned, "behavior_passed": passed,
        "behavior_pass_rate": passed / len(outcomes) if outcomes else None,
        "model_cases_total": len(model_cases), "model_cases_passed": sum(row["passed"] for row in model_cases),
        "actual_model_calling_cases": sum(row.get('model_calls', 0) > 0 for row in outcomes),
        "model_calls": len(calls), "model_stages": stage_summary(calls), "model_usage": model_summary(calls),
        "errors": dict(Counter(row["error_code"] for row in outcomes if row.get("error_code"))),
        "median_case_seconds": round(statistics.median(row["elapsed_ms"] / 1000 for row in outcomes), 3) if outcomes else None,
        "cases": outcomes}
    for field in ("task", "level"):
        result["by_" + field] = {}
        for value in sorted({row[field] for row in outcomes}):
            rows = [row for row in outcomes if row[field] == value]
            result["by_" + field][value] = {"total": len(rows), "passed": sum(row["passed"] for row in rows)}
    return result


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default="Qwen/Qwen2.5-3B-Instruct")
    parser.add_argument("--revision")
    parser.add_argument("--intake-model")
    parser.add_argument("--intake-revision")
    parser.add_argument("--device-index", type=int, default=0)
    parser.add_argument("--shard-index", type=int, default=0)
    parser.add_argument("--shard-count", type=int, default=1)
    parser.add_argument("--experiment-id", default="magi-kaggle-local")
    parser.add_argument("--trace-recording", action="store_true")
    parser.add_argument("--trace-stream", action="store_true")
    parser.add_argument("--max-seconds", type=int, default=1200)
    parser.add_argument("--modes", nargs="+", choices=("full", "catalog_fast"), default=["full", "catalog_fast"])
    from harness import VARIANTS
    parser.add_argument("--harnesses", nargs="+", choices=VARIANTS, default=["baseline"])
    args = parser.parse_args()
    args.trace_recording = args.trace_recording or args.trace_stream
    if not 0 <= args.shard_index < args.shard_count:
        parser.error("Invalid shard index/count.")
    args.output.mkdir(parents=True, exist_ok=False)
    os.environ.update(IAC_TRACE_PROVIDER="disabled", IAC_TRACING="0", IAC_LANGFUSE="0",
        LANGSMITH_TRACING="false", IAC_COST_PROVIDER="disabled", USE_TF="0", USE_FLAX="0",
        TOKENIZERS_PARALLELISM="false", HF_HUB_DISABLE_XET="1")
    manifest = verify_inputs(args.input)
    sys.path.insert(0, str(args.input / "magi-engine.zip"))
    sys.path.insert(0, str(args.input))
    from iac_agent.evaluation.runner import evaluate, load_cases
    from iac_agent.workflow import Workflow
    import torch
    print(json.dumps({"event": "environment", "python": platform.python_version(),
        "torch": torch.__version__, "cuda": torch.cuda.is_available(),
        "gpus": [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]}, ensure_ascii=False), flush=True)
    all_cases = load_cases(args.input / "cases.json")
    cases = [case for index, case in enumerate(all_cases) if index % args.shard_count == args.shard_index]
    baseline = evaluate(cases, Workflow(ec2_access_policy="require_explicit"))
    save_json(args.output / "fixture-baseline.json", baseline)
    if manifest.get('fixture_gate', True) and baseline["behavior_passed"] != len(cases):
        raise RuntimeError("Fixture baseline failed; stop before spending GPU time on model evaluation.")
    loading = perf_counter()
    from iac_agent.tracing import observe, span, trace_id
    if args.trace_recording:
        TransformersJSONModel.generate = observe('model.generate', 'generation')(TransformersJSONModel.generate)
    model = TransformersJSONModel(args.model, args.output, device_index=args.device_index, revision=args.revision)
    generation_load_seconds = perf_counter() - loading
    intake_model = model
    intake_load_seconds = 0.0
    if args.intake_model:
        intake_started = perf_counter()
        intake_model = TransformersJSONModel(args.intake_model, args.output, device_index=args.device_index,
            revision=args.intake_revision, role="intake", shared_calls=model.calls)
        intake_load_seconds = perf_counter() - intake_started
    from harness import Enforcer, schema_for, report_modes, INTAKE_CHECKLIST, uses_constraints
    from prompting import extraction_prompt
    enforcer_setup_seconds = 0
    if any(uses_constraints(value) for value in args.harnesses):
        setup_started = perf_counter()
        model.enforcer = Enforcer(model.tokenizer)
        if intake_model is not model:
            intake_model.enforcer = Enforcer(intake_model.tokenizer)
        enforcer_setup_seconds = round(perf_counter() - setup_started, 3)
    environment = {"model": args.model, "model_revision": model.revision,
        "intake_model": args.intake_model or args.model,
        "intake_model_revision": intake_model.revision,
        "model_roles": {"intake": intake_model.model_id, "generation": model.model_id},
        "model_load_seconds": round(generation_load_seconds + intake_load_seconds, 3),
        "generation_model_load_seconds": round(generation_load_seconds, 3),
        "intake_model_load_seconds": round(intake_load_seconds, 3), "python": platform.python_version(),
        "packages": {name: version(name) for name in ("torch", "transformers", "accelerate", "python-hcl2")},
        "gpu": torch.cuda.get_device_name(args.device_index), "device_index": args.device_index,
        "dtype": "float16", "seed": manifest["seed"],
        "max_new_tokens": model.max_new_tokens, "decoding": "greedy", "validation": "catalog",
        "source_dataset_sha256": manifest["source_dataset_sha256"], "bundle_sha256": manifest["bundle_sha256"],
        "cases_sha256": manifest["cases_sha256"], "deployability_measured": False,
        "dataset_kind": "internal synthetic template-derived regression", "inspection_calls_model": False,
        "dataset_total": len(all_cases), "shard_index": args.shard_index, "shard_count": args.shard_count,
        "experiment_id": args.experiment_id, "trace_recording": args.trace_recording,
        "trace_stream": args.trace_stream,
        "harnesses": args.harnesses, "harness_provenance": manifest.get('harness_provenance'),
        "chat_template_sha256": hashlib.sha256(model.tokenizer.chat_template.encode()).hexdigest(),
        "intake_chat_template_sha256": hashlib.sha256(intake_model.tokenizer.chat_template.encode()).hexdigest(),
        "prompting_sha256": manifest.get('helper_hashes', {}).get('prompting.py'),
        "enforcer_setup_seconds": enforcer_setup_seconds,
        "trace_delivery": ("live Kaggle SSE relay" if args.trace_stream else
                           "host upload after Kaggle completion" if args.trace_recording else "disabled")}
    save_json(args.output / "environment.json", environment)
    recording = None
    if args.trace_recording:
        from trace_io import TraceRecording
        recording = TraceRecording(args.output, stream=args.trace_stream)
        atexit.register(recording.close)
    reports = []
    started = perf_counter()
    class DiagnosticWorkflow(Workflow):
        def _intake(self, request, answers):
            facts, unsupported = super()._intake(request, answers)
            with (args.output / 'intake-decisions.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'case_id': model.case_id, 'mode': model.mode,
                    'facts': facts, 'unsupported': unsupported}, ensure_ascii=False) + '\n')
            return facts, unsupported

        def _generate(self, prompt, context, validate, *, model=None):
            target = model or self.model
            prompt = extraction_prompt(prompt, context, target.harness)
            target.active_schema = schema_for(prompt, context) if uses_constraints(target.harness) else None
            if target.harness == 'lmfe_checklist' and 'request' in context and 'pending_question' not in context:
                prompt += INTAKE_CHECKLIST
            def checked(value):
                try:
                    return validate(value)
                except Exception as error:
                    with (args.output / "schema-errors.jsonl").open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps({"case_id": target.case_id, "mode": target.mode,
                            "stage": target.stage, "call": len(target.calls),
                            "code": getattr(error, "code", type(error).__name__), "message": str(error)}) + "\n")
                    raise
            return super()._generate(prompt, context, checked, model=target)
    for mode, workflow_mode, harness in report_modes(args.modes, args.harnesses):
        model.harness = harness
        intake_model.harness = harness
        workflow = DiagnosticWorkflow(model=model, validation="catalog", engine="python", llm_call_mode=workflow_mode,
                            ec2_access_policy="require_explicit", knowledge=None, cost_estimator=None,
                            intake_mode=harness.removeprefix('intake_') if harness.startswith('intake_') else 'legacy',
                            intake_model=intake_model)
        outcomes, mode_calls_start = [], len(model.calls)
        for case in cases:
            if perf_counter() - started >= args.max_seconds:
                break
            model.case_id, model.mode = case["id"], mode
            intake_model.case_id, intake_model.mode = case["id"], mode
            offset = len(model.calls)
            observed = ObservedWorkflow(workflow, model, intake_model, args.output, case["id"])
            with span('kaggle.case', 'agent', root=True, session_id=args.experiment_id,
                    input={key: case[key] for key in ('prompt', 'answers', 'files') if key in case},
                    metadata={'experiment_id': args.experiment_id, 'case_id': case['id'], 'mode': mode,
                              'task': case['task'], 'level': case['level'], 'shard': args.shard_index,
                              'harness': harness}) as item:
                report = evaluate([case], observed)
                row = report["cases"][0]
                row.update(events=observed.events, model_calls=len(model.calls) - offset,
                           execution_budget=getattr(observed, "budget", None), trace_id=trace_id())
                item.update(output=row, metadata={'passed': row['passed'], 'status': row['status']},
                    **({'level': 'ERROR', 'status_message': row.get('error_code') or 'EVALUATION_FAILED'}
                       if not row['passed'] else {}))
            if recording:
                recording.flush()
            outcomes.append(row)
            aggregate = summarize(mode, outcomes, model.calls[mode_calls_start:], len(cases))
            save_json(args.output / (mode + ".json"), aggregate)
            print(json.dumps({"event": "case", "shard": args.shard_index, "mode": mode, "id": row["id"], "task": row["task"],
                "passed": row["passed"], "error": row["error_code"], "seconds": row["elapsed_ms"] / 1000,
                "model_calls": row["model_calls"]}, ensure_ascii=False), flush=True)
        reports.append(summarize(mode, outcomes, model.calls[mode_calls_start:], len(cases)))
    comparison = {"environment": environment, "elapsed_seconds": round(perf_counter() - started, 3),
        "modes": [{key: value for key, value in report.items() if key != "cases"} for report in reports],
        "complete": all(report["complete"] for report in reports)}
    save_json(args.output / "comparison.json", comparison)
    if recording:
        recording.close()
        save_json(args.output / 'trace-recording.json', {'spans': recording.count, 'experiment_id': args.experiment_id})
    with (args.output / "cases.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["mode", "id", "task", "level", "passed", "status", "error_code", "elapsed_ms", "model_calls"])
        writer.writeheader()
        for report in reports:
            for row in report["cases"]:
                writer.writerow({"mode": report["mode"], **{key: row.get(key) for key in writer.fieldnames if key != "mode"}})
    print(json.dumps({"event": "finished", **comparison}, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        raise
