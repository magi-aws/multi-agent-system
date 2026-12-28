"""Generate recorded DeepSeek blueprint labels in Kaggle; quarantine failures."""

import argparse
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from blueprint_data import BLUEPRINT_SCHEMA, digest, validate_blueprint
from collect import acceptable

HERE = Path(__file__).resolve().parent
SCENARIOS = (
    "complete_request",
    "missing_detail",
    "contradiction",
    "correction",
    "code_edit",
    "assistant_proposal",
)


def call_teacher(
    key, messages, model, label, raw_directory, *, max_tokens=8192, temperature=0.6
):
    """Persist request/response bodies, never credentials or request headers."""
    payload = {
        "model": model,
        "messages": messages,
        "response_format": {"type": "json_object"},
        "max_tokens": max_tokens,
        "temperature": temperature,
        "thinking": {"type": "disabled"},
    }
    path = raw_directory / (digest({"label": label, "payload": payload}) + ".json")
    if path.exists():
        return json.loads(path.read_text())
    record = {"label": label, "request": payload, "status": "ERROR", "attempts": []}
    started = time.perf_counter()
    for attempt in range(3):
        try:
            request = Request(
                "https://api.deepseek.com/chat/completions",
                data=json.dumps(payload).encode(),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + key,
                },
                method="POST",
            )
            with urlopen(request, timeout=180) as response:
                result = json.load(response)
            record["response"] = result
            choice = result["choices"][0]
            if choice.get("finish_reason") != "stop":
                raise ValueError("Teacher did not finish its completion")
            value = json.loads(choice["message"]["content"])
            if not isinstance(value, dict):
                raise TypeError("Teacher output is not a JSON object")
            record.update(status="OK", output=value)
            break
        except HTTPError as error:
            record["attempts"].append({"attempt": attempt, "http_status": error.code})
            record["error"] = "HTTP " + str(error.code)
            if error.code not in {408, 429, 500, 502, 503, 504}:
                break
            retry_after = error.headers.get("Retry-After")
            wait = (
                float(retry_after)
                if retry_after and retry_after.isdigit()
                else 2**attempt
            )
            if wait > 30:
                break
            time.sleep(wait)
        except (
            OSError,
            URLError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
        ) as error:
            record["error"] = (
                str(error) if isinstance(error, ValueError) else type(error).__name__
            )
            break
    record["elapsed_seconds"] = time.perf_counter() - started
    with path.open("x") as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return record


def split_for(family: str) -> str:
    value = (
        int(
            hashlib.sha256(("blueprint-split-v1:" + family).encode()).hexdigest()[:8],
            16,
        )
        % 10
    )
    return "test" if value == 0 else "validation" if value == 1 else "train"


def example(seed, language, scenario, key, model, output):
    prompt = (HERE / "prompts/intake-label-v1.md").read_text()
    data = {
        "source_format": seed["source_format"],
        "artifact_scope": seed["artifact_scope"],
        "source_files": seed["files"],
        "source_graph": seed["source_graph"],
        "language": language,
        "scenario": scenario,
        "blueprint_schema": BLUEPRINT_SCHEMA,
    }
    identifier = seed["id"] + ":" + language + ":" + scenario
    raw = call_teacher(
        key,
        [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
        ],
        model,
        identifier,
        output / "raw-calls",
    )
    result = {
        "id": identifier,
        "task": "intake",
        "language": language,
        "scenario": scenario,
        "seed_id": seed["id"],
        "family": seed["family"],
        "split": split_for(seed["family"]),
        "provenance": seed["provenance"],
        "label_origin": "synthetic_deepseek",
        "teacher": model,
        "independent_human_review": False,
        "status": "QUARANTINED",
    }
    if raw["status"] != "OK":
        result["validation_error"] = raw.get("error", "Teacher call failed")
        return result
    value = raw["output"]
    result["candidate"] = value
    try:
        if set(value) != {
            "conversation",
            "input_files",
            "blueprint",
            "annotation_notes",
        }:
            raise ValueError("Unexpected teacher example keys")
        conversation = value["conversation"]
        if (
            not isinstance(conversation, list)
            or not conversation
            or conversation[-1]["role"] != "user"
        ):
            raise ValueError("Conversation must end in a user message")
        if any(
            set(row) != {"role", "content"}
            or row["role"] not in {"user", "assistant"}
            or not isinstance(row["content"], str)
            for row in conversation
        ):
            raise ValueError("Invalid conversation messages")
        if not isinstance(value["input_files"], dict) or any(
            not isinstance(name, str) or not isinstance(content, str)
            for name, content in value["input_files"].items()
        ):
            raise ValueError("Invalid input files")
        if scenario != "code_edit" and value["input_files"]:
            raise ValueError("Non-code scenario must not leak source files")
        if scenario == "code_edit" and value["input_files"] != seed["files"]:
            raise ValueError("Code-edit input must preserve the exact source files")
        blueprint = validate_blueprint(
            value["blueprint"], conversation, value["input_files"]
        )
        should_be_ready = scenario in {"complete_request", "correction", "code_edit"}
        if blueprint["ready"] != should_be_ready:
            raise ValueError("Scenario/readiness mismatch")
        if scenario == "contradiction" and not blueprint["conflicts"]:
            raise ValueError("Contradiction scenario requires explicit conflicts")
        if scenario == "assistant_proposal" and not blueprint["proposals"]:
            raise ValueError(
                "Assistant-proposal scenario must retain proposals separately"
            )
        sources = {row["source"] for row in blueprint["evidence"]}
        if scenario == "code_edit" and not any(
            source.startswith("file:") for source in sources
        ):
            raise ValueError("Code-edit labels need source-file evidence")
        result.update(
            status="STRUCTURALLY_VALID_PENDING_SEMANTIC_REVIEW",
            conversation=conversation,
            input_files=value["input_files"],
            blueprint=blueprint,
            annotation_notes=value["annotation_notes"],
        )
        result.pop("candidate")
    except (ValueError, KeyError, TypeError, IndexError) as error:
        result["validation_error"] = str(error)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed-limit", type=int, default=4)
    parser.add_argument(
        "--scenarios",
        nargs="+",
        choices=SCENARIOS,
        default=["complete_request", "missing_detail"],
    )
    parser.add_argument(
        "--languages", nargs="+", choices=["vi", "en"], default=["vi", "en"]
    )
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--max-calls", type=int, default=32)
    args = parser.parse_args()
    from kaggle_secrets import UserSecretsClient

    key = UserSecretsClient().get_secret("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError(
            "DeepSeek secret unavailable; no credential fallback or upload is allowed"
        )
    seeds = [json.loads(line) for line in args.seeds.read_text().splitlines() if line]
    # Interleave formats so the first pilot covers both code languages.
    grouped = {
        fmt: [row for row in seeds if row["source_format"] == fmt]
        for fmt in ("terraform", "cloudformation")
    }
    seeds = [
        rows[index]
        for index in range(max(map(len, grouped.values())))
        for rows in grouped.values()
        if index < len(rows)
    ][: args.seed_limit]
    jobs = [
        (seed, language, scenario)
        for seed in seeds
        for language in args.languages
        for scenario in args.scenarios
    ]
    filtered, rejected_sources = [], []
    for seed in seeds:
        try:
            graph, _ = acceptable(
                next(iter(seed["files"].values())), seed["source_format"], set()
            )
            seed["source_graph"] = {
                name: value for name, value in graph.items() if name != "parsed"
            }
            filtered.append(seed)
        except Exception as error:  # noqa: BLE001 - record unusable source seeds before model calls.
            rejected_sources.append({"seed_id": seed["id"], "reason": str(error)})
    seeds = filtered
    if len(jobs) > args.max_calls:
        raise ValueError("Planned teacher calls exceed explicit batch budget")
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "raw-calls").mkdir()
    with (args.output / "rejected-sources.json").open("x") as stream:
        json.dump(rejected_sources, stream, ensure_ascii=False, indent=2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        records = list(
            pool.map(lambda job: example(*job, key, args.model, args.output), jobs)
        )
    for name, selected in [
        ("examples.jsonl", records),
        (
            "quarantine.jsonl",
            [row for row in records if row["status"] == "QUARANTINED"],
        ),
    ]:
        with (args.output / name).open("x") as stream:
            for record in selected:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    manifest = {
        "schema": "magi.blueprint-label-batch.v1",
        "examples": len(records),
        "structurally_valid": sum(row["status"] != "QUARANTINED" for row in records),
        "quarantined": sum(row["status"] == "QUARANTINED" for row in records),
        "teacher": args.model,
        "max_output_tokens_per_call": 8192,
        "max_calls": args.max_calls,
        "seeds_sha256": hashlib.sha256(args.seeds.read_bytes()).hexdigest(),
        "prompt_sha256": hashlib.sha256(
            (HERE / "prompts/intake-label-v1.md").read_bytes()
        ).hexdigest(),
        "contract_sha256": digest(BLUEPRINT_SCHEMA),
        "training_ready": False,
        "source_rejections": len(rejected_sources),
        "next_gate": "Independent semantic/source review before any SFT export",
    }
    with (args.output / "label-manifest.json").open("x") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
    print(json.dumps(manifest), flush=True)


if __name__ == "__main__":
    main()
