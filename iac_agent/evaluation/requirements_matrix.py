"""Evaluate a configurable requirements method with independent role models."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from dotenv import dotenv_values

from ..requirements.methods import METHODS
from ..requirements.methods.common import PROMPTS, Context
from ..requirements.registry import ModelRegistry
from ..requirements.runtime import JsonClient
from .requirements import aggregate, dataset_hash, load_cases, select_cases


def run(cases, roles, method, output, repeats, manifest):
    output.mkdir(parents=True, exist_ok=False)
    with (output / "manifest.json").open("x") as stream:
        stream.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    clients = list({id(client): client for client in roles.values()}.values())
    model_label = roles["extractor"].model_id
    if len({client.model_id for client in clients}) > 1:
        model_label += " + critic=" + roles["critic"].model_id
    records = []
    for repeat in range(repeats):
        for case in cases:
            offsets = {id(client): len(client.records) for client in clients}
            started = perf_counter()
            context = Context(
                {key: case[key] for key in ("user_prompt", "history")},
                roles,
                f"{output.resolve()}:{case['id']}:{repeat}",
                method,
            )
            row = {
                "case_id": case["id"],
                "model": model_label,
                "method": method,
                "repeat": repeat,
            }
            try:
                row.update(output=METHODS[method](context), status="OK")
            except Exception as error:  # noqa: BLE001 - isolate trials and preserve failure evidence.
                row.update(
                    output=None,
                    status="ERROR",
                    error=str(error),
                    error_type=type(error).__name__,
                )
            calls = [
                call
                for client in clients
                for call in client.records[offsets[id(client)] :]
            ]
            estimates = [call.get("estimated_cost_usd_bounds") for call in calls]
            row.update(
                calls=calls,
                diagnostics=context.diagnostics,
                elapsed_seconds=sum(
                    call["elapsed_seconds"] + call.get("retry_sleep_seconds", 0)
                    for call in calls
                ),
                observed_wall_seconds=perf_counter() - started,
                model_calls=len(calls),
                fresh_api_calls=sum(
                    not call.get("cache_reused", False) for call in calls
                ),
                input_tokens=sum(
                    call.get("usage", {}).get("prompt_tokens", 0) for call in calls
                ),
                output_tokens=sum(
                    call.get("usage", {}).get("completion_tokens", 0) for call in calls
                ),
                rate_limit_errors=sum(call.get("http_status") == 429 for call in calls),
                cost_usd=sum(item["high"] for item in estimates)
                if estimates and all(estimates)
                else None,
            )
            records.append(row)
            with (output / "predictions.jsonl").open("a") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            if len(records) % 10 == 0:
                print(
                    json.dumps(
                        {
                            "method": method,
                            "model": model_label,
                            "trials": len(records),
                            "planned": len(cases) * repeats,
                            "errors": sum(
                                item["status"] == "ERROR" for item in records
                            ),
                        }
                    ),
                    flush=True,
                )
    summary, grades = aggregate(cases, records, repeats)
    for name, value in [
        ("summary.json", json.dumps(summary, ensure_ascii=False, indent=2) + "\n"),
        (
            "grades.jsonl",
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in grades),
        ),
    ]:
        with (output / name).open("x") as stream:
            stream.write(value)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cases", type=Path, default=Path("eval/requirements/cases.json")
    )
    parser.add_argument("--method", choices=METHODS, required=True)
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--critic-model")
    parser.add_argument("--synthesizer-model")
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--cache", type=Path, default=Path(".iac-agent/requirements-cache")
    )
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--registry", type=Path, default=Path("config/requirements-models.yaml")
    )
    parser.add_argument("--profile")
    args = parser.parse_args()
    if args.repeats < 3:
        parser.error("At least three independent replicates required")
    key = dotenv_values(args.env).get("DEEPSEEK_API_KEY")
    if not key and not args.profile:
        parser.error("Configured env file has no DeepSeek key")
    cases = select_cases(load_cases(args.cases), args.limit)
    model_ids = {
        "extractor": args.model,
        "critic": args.critic_model or args.model,
        "synthesizer": args.synthesizer_model or args.model,
    }
    if args.profile:
        roles = ModelRegistry(
            args.registry, dotenv_values(args.env), args.cache
        ).profile(args.profile)
        model_ids = {role: client.model_id for role, client in roles.items()}
    else:
        clients = {
            name: JsonClient(name, key, cache=args.cache)
            for name in set(model_ids.values())
        }
        roles = {role: clients[name] for role, name in model_ids.items()}
    manifest = {
        "dataset_sha256": dataset_hash(args.cases),
        "case_ids": [case["id"] for case in cases],
        "roles": model_ids,
        "method": args.method,
        "repeats": args.repeats,
        "max_tokens": 1024,
        "temperature": 0,
        "thinking": False,
        "self_consistency_temperature": 0.7,
        "created_at": datetime.now(UTC).isoformat(),
        "prompt_hashes": {
            path.name: dataset_hash(path)
            for path in sorted(PROMPTS.glob("*"))
            if path.is_file()
        },
        "method_hashes": {
            path.name: dataset_hash(path)
            for path in Path(__file__)
            .parents[1]
            .joinpath("requirements/methods")
            .glob("*.py")
        },
        "grader_sha256": dataset_hash(Path(__file__).with_name("requirements.py")),
        "contract_sha256": dataset_hash(
            Path(__file__).parents[1] / "requirements/contract.py"
        ),
        "decoder": "JSON-object mode plus post-generation schema validation; not token-level schema filtering",
        "cache_policy": "same independent trial only; no cross-replicate deduplication",
    }
    if args.profile:
        manifest.update(
            profile=args.profile,
            registry_sha256=dataset_hash(args.registry),
            cost_note="Observed token usage × published low/high price bounds; cost_usd is upper estimate, not a billing receipt.",
        )
    summary = run(cases, roles, args.method, args.output, args.repeats, manifest)
    print(json.dumps({"complete": summary["complete"], "output": str(args.output)}))


if __name__ == "__main__":
    main()
