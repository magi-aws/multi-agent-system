"""Run the frozen conversational baseline on Kaggle without uploading API keys or gold."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import zipfile
from importlib.metadata import version
from pathlib import Path
from time import perf_counter


def worker(args):
    from local_model import TransformersJSONModel

    from iac_agent.budget import Budget, Limits
    from iac_agent.requirements.legacy import from_interpretation
    from iac_agent.requirements.methods import METHODS
    from iac_agent.requirements.methods.common import Context
    from iac_agent.requirements.runtime import baseline_context

    output = args.output / f"shard-{args.worker:02}"
    output.mkdir(parents=True, exist_ok=False)
    model = TransformersJSONModel(
        args.model,
        output,
        max_new_tokens=1024,
        device_index=args.worker,
        revision=args.revision,
        context_limit=4096 if args.method == "baseline" else 8192,
    )
    (output / "environment.json").write_text(
        json.dumps(
            {
                "model": args.model,
                "revision": model.revision,
                "gpu": model.torch.cuda.get_device_name(args.worker),
                "dtype": "float16",
                "torch": model.torch.__version__,
                "transformers": version("transformers"),
                "max_new_tokens": 1024,
                "decoding": "greedy",
                "context_limit": model.context_limit,
                "chat_template_sha256": hashlib.sha256(
                    model.tokenizer.chat_template.encode()
                ).hexdigest(),
            },
            indent=2,
        )
        + "\n"
    )
    model.stage, model.mode = "REQUIREMENTS", args.method
    prompt = (args.input / "legacy-app-v1.md").read_text()
    cases = json.loads((args.input / "inputs.json").read_text())
    started = perf_counter()
    budget = Budget(Limits(model_calls=100, tool_calls=1, seconds=args.max_seconds))

    class LocalClient:
        def complete(self, messages, **options):
            model.messages_override = messages
            try:
                return model.generate(
                    messages[0]["content"], json.loads(messages[-1]["content"])
                )
            finally:
                model.messages_override = None

    local = LocalClient()
    for repeat in range(args.repeats):
        for index, case in enumerate(cases):
            if index % 2 != args.worker:
                continue
            if perf_counter() - started >= args.max_seconds:
                return
            model.case_id = case["id"]
            context, messages = baseline_context(
                case["user_prompt"], case.get("history", [])
            )
            offset = len(model.calls)
            row = {
                "case_id": case["id"],
                "model": args.model,
                "method": args.method,
                "repeat": repeat,
            }
            try:
                with budget.activate():
                    if args.method == "baseline":
                        raw = model.generate(prompt, context)
                        row.update(
                            output=from_interpretation(raw, messages),
                            legacy_output=raw,
                            status="OK",
                        )
                    else:
                        method_context = Context(
                            {
                                "user_prompt": case["user_prompt"],
                                "history": case.get("history", []),
                            },
                            {
                                role: local
                                for role in ("extractor", "critic", "synthesizer")
                            },
                            f"{case['id']}:{repeat}",
                            args.method,
                        )
                        row.update(
                            output=METHODS[args.method](method_context),
                            status="OK",
                            diagnostics=method_context.diagnostics,
                        )
            except Exception as error:  # noqa: BLE001 - retain every failed benchmark trial.
                row.update(
                    output=None,
                    status="ERROR",
                    error_code=getattr(error, "code", type(error).__name__),
                    error_type=type(error).__name__,
                    error=str(error),
                )
            calls = model.calls[offset:]
            row.update(
                elapsed_seconds=sum(call["elapsed_seconds"] for call in calls),
                model_calls=len(calls),
                input_tokens=sum(call.get("input_tokens", 0) for call in calls),
                output_tokens=sum(call.get("output_tokens", 0) for call in calls),
                rate_limit_errors=0,
                cost_usd=0,
                calls=calls,
            )
            with (output / "predictions.jsonl").open("a") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(
                json.dumps(
                    {
                        "event": "requirements_trial",
                        "case_id": case["id"],
                        "repeat": repeat,
                        "worker": args.worker,
                        "status": row["status"],
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default="Qwen/Qwen2.5-3B-Instruct")
    parser.add_argument(
        "--revision", default="aa8e72537993ba99e69dfaafa59ed015b17504d1"
    )
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--max-seconds", type=int, default=480)
    parser.add_argument("--worker", type=int, choices=(0, 1))
    parser.add_argument(
        "--method", choices=("baseline", "structured", "fewshot"), default="baseline"
    )
    args = parser.parse_args()
    os.environ.update(
        IAC_TRACE_PROVIDER="disabled",
        IAC_TRACING="0",
        IAC_LANGFUSE="0",
        LANGSMITH_TRACING="false",
        HF_HUB_DISABLE_XET="1",
    )
    if args.worker is not None:
        worker(args)
        return
    args.output.mkdir(parents=True, exist_ok=False)
    processes = []
    try:
        for index in range(2):
            command = [
                sys.executable,
                __file__,
                "--input",
                str(args.input),
                "--output",
                str(args.output),
                "--model",
                args.model,
                "--revision",
                args.revision,
                "--repeats",
                str(args.repeats),
                "--max-seconds",
                str(args.max_seconds),
                "--worker",
                str(index),
                "--method",
                args.method,
            ]
            processes.append(subprocess.Popen(command))
        codes = [process.wait() for process in processes]
        if any(codes):
            raise RuntimeError("Worker errors: " + str(codes))
        records = [
            json.loads(line)
            for path in sorted(args.output.glob("shard-*/predictions.jsonl"))
            for line in path.read_text().splitlines()
        ]
        with (args.output / "predictions.jsonl").open("x") as stream:
            stream.write(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records)
            )
        planned = (
            len(json.loads((args.input / "inputs.json").read_text())) * args.repeats
        )
        (args.output / "completion.json").write_text(
            json.dumps(
                {
                    "planned": planned,
                    "completed": len(records),
                    "complete": len(records) == planned,
                    "model": args.model,
                    "revision": args.revision,
                    "method": args.method,
                    "max_new_tokens": 1024,
                    "decoding": "greedy",
                    "temperature": 0,
                    "thinking": False,
                }
            )
            + "\n"
        )
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)
        with zipfile.ZipFile(
            args.output.with_suffix(".zip"), "x", zipfile.ZIP_DEFLATED
        ) as archive:
            for path in sorted(args.output.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(args.output.parent).as_posix())
        print(
            json.dumps(
                {
                    "event": "output_archive",
                    "path": str(args.output.with_suffix(".zip")),
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
