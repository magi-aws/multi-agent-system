"""Run independent baseline replicates, recording raw calls before grading."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from dotenv import dotenv_values

from ..requirements.legacy import from_interpretation
from ..requirements.runtime import JsonClient, baseline_context, legacy_prompt
from .requirements import aggregate, dataset_hash, load_cases, select_cases


def run(cases, client, output: Path, repeats: int, *, resume: bool = False):
    output.mkdir(parents=True, exist_ok=resume)
    predictions_path = output / "predictions.jsonl"
    records = (
        [json.loads(line) for line in predictions_path.read_text().splitlines()]
        if resume and predictions_path.exists()
        else []
    )
    completed = {(row["case_id"], row["repeat"]) for row in records}
    for repeat in range(repeats):
        for case in cases:
            if (case["id"], repeat) in completed:
                continue
            offset, started = len(client.records), perf_counter()
            trial = f"{output.resolve()}:{case['id']}:{repeat}"
            context, messages = baseline_context(
                case["user_prompt"], case.get("history", [])
            )
            row = {
                "case_id": case["id"],
                "model": client.model_id,
                "method": "baseline",
                "repeat": repeat,
            }
            try:
                raw = client.complete(
                    [
                        {"role": "system", "content": legacy_prompt()},
                        {
                            "role": "user",
                            "content": json.dumps(context, ensure_ascii=False),
                        },
                    ],
                    trial=trial,
                    label="baseline",
                )
                row.update(
                    output=from_interpretation(raw, messages),
                    legacy_output=raw,
                    status="OK",
                )
            except Exception as error:  # noqa: BLE001 - isolate trials and preserve failure evidence.
                row.update(
                    output=None,
                    status="ERROR",
                    error=str(error),
                    error_type=type(error).__name__,
                )
            calls = client.records[offset:]
            row.update(
                elapsed_seconds=sum(call["elapsed_seconds"] for call in calls),
                observed_wall_seconds=round(perf_counter() - started, 6),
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
                calls=calls,
            )
            records.append(row)
            with predictions_path.open("a") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(
                json.dumps(
                    {
                        "model": client.model_id,
                        "method": "baseline",
                        "case_id": case["id"],
                        "repeat": repeat,
                        "status": row["status"],
                    }
                ),
                flush=True,
            )
    summary, grades = aggregate(cases, records, repeats)
    if not (output / "summary.json").exists():
        with (output / "summary.json").open("x") as stream:
            stream.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
        with (output / "grades.jsonl").open("x") as stream:
            stream.write(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in grades)
            )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cases", type=Path, default=Path("eval/requirements/cases.json")
    )
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--cache", type=Path, default=Path(".iac-agent/requirements-cache")
    )
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.repeats < 3:
        parser.error("At least three independent replicates are required")
    key = dotenv_values(args.env).get("DEEPSEEK_API_KEY")
    if not key:
        parser.error("The configured env file has no DeepSeek key")
    cases = select_cases(load_cases(args.cases), args.limit)
    client = JsonClient(args.model, key, cache=args.cache)
    manifest = {
        "dataset_sha256": dataset_hash(args.cases),
        "case_ids": [case["id"] for case in cases],
        "prompt_sha256": hashlib.sha256(legacy_prompt().encode()).hexdigest(),
        "runner_sha256": dataset_hash(Path(__file__)),
        "adapter_sha256": dataset_hash(
            Path(__file__).parents[1] / "requirements/legacy.py"
        ),
        "metrics_sha256": dataset_hash(Path(__file__).with_name("requirements.py")),
        "created_at": datetime.now(UTC).isoformat(),
        "model": args.model,
        "temperature": client.temperature,
        "max_tokens": client.max_tokens,
        "thinking": client.thinking,
        "repeats": args.repeats,
        "baseline_contract": "Existing app prompt; one call; canonical projection of structured facts. Free-text normalized requests and legacy assumption strings are retained raw and not semantically graded.",
        "cache_policy": "Resume same independent trial only; replicate IDs have distinct request hashes.",
        "production_difference": "Controlled non-thinking, temperature=0, 1024-token benchmark budget; Phase 0 retained actual production settings.",
    }
    if args.output.exists():
        if not args.resume:
            parser.error("Output already exists; use a new directory or --resume")
        old = json.loads((args.output / "manifest.json").read_text())
        if any(
            old.get(key) != value
            for key, value in manifest.items()
            if key != "created_at"
        ):
            parser.error("Resume would change the frozen run configuration")
    else:
        args.output.mkdir(parents=True)
        with (args.output / "manifest.json").open("x") as stream:
            stream.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    summary = run(cases, client, args.output, args.repeats, resume=True)
    print(json.dumps({"complete": summary["complete"], "output": str(args.output)}))


if __name__ == "__main__":
    main()
