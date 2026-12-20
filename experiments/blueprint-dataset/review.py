"""Audit candidate labels with source checks and a recorded second model."""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from blueprint_data import validate_blueprint
from label import call_teacher

HERE = Path(__file__).resolve().parent


def review_one(row, key, model, output):
    result = {
        **row,
        "status": "QUARANTINED",
        "semantic_review": {"model": model, "human_review": False},
    }
    if row["status"] == "QUARANTINED":
        result["semantic_review"]["not_run_reason"] = "Failed structural/source checks"
        return result
    try:
        validate_blueprint(row["blueprint"], row["conversation"], row["input_files"])
    except (ValueError, TypeError, KeyError) as error:
        result["semantic_review"]["not_run_reason"] = str(error)
        return result
    visible = {
        key: row[key]
        for key in (
            "scenario",
            "conversation",
            "input_files",
            "blueprint",
            "annotation_notes",
        )
    }
    prompt = (HERE / "prompts/review-label-v1.md").read_text()
    raw = call_teacher(
        key,
        [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(visible, ensure_ascii=False)},
        ],
        model,
        row["id"] + ":semantic-review",
        output / "raw-review-calls",
        max_tokens=2048,
        temperature=0,
    )
    if raw["status"] != "OK":
        result["semantic_review"]["error"] = raw.get("error", "Reviewer call failed")
        return result
    verdict = raw["output"]
    required = {
        "verdict",
        "issues",
        "grounding_correct",
        "intent_correct",
        "readiness_correct",
        "code_context_correct",
    }
    result["semantic_review"]["verdict"] = verdict
    if (
        not isinstance(verdict, dict)
        or set(verdict) != required
        or not isinstance(verdict["verdict"], str)
        or verdict["verdict"] not in {"accept", "reject"}
        or not isinstance(verdict["issues"], list)
        or any(not isinstance(item, str) for item in verdict["issues"])
    ):
        result["semantic_review"]["error"] = "Invalid reviewer contract"
        return result
    if any(
        type(verdict[name]) is not bool for name in required - {"verdict", "issues"}
    ):
        result["semantic_review"]["error"] = "Reviewer flags must be booleans"
        return result
    if (
        verdict["verdict"] == "accept"
        and not verdict["issues"]
        and all(verdict[name] is True for name in required - {"verdict", "issues"})
    ):
        result["status"] = "MACHINE_REVIEW_ACCEPTED"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--examples", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default="deepseek-v4-pro")
    parser.add_argument("--max-calls", type=int, default=32)
    args = parser.parse_args()
    from kaggle_secrets import UserSecretsClient

    key = UserSecretsClient().get_secret("DEEPSEEK_API_KEY")
    rows = [json.loads(line) for line in args.examples.read_text().splitlines() if line]
    if len(rows) > args.max_calls:
        raise ValueError("Review batch exceeds explicit call budget")
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "raw-review-calls").mkdir()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(lambda row: review_one(row, key, args.model, args.output), rows)
        )
    with (args.output / "reviewed-examples.jsonl").open("x") as stream:
        for row in results:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    summary = {
        "schema": "magi.blueprint-review-batch.v1",
        "examples": len(results),
        "machine_accepted": sum(
            row["status"] == "MACHINE_REVIEW_ACCEPTED" for row in results
        ),
        "quarantined": sum(row["status"] == "QUARANTINED" for row in results),
        "review_model": args.model,
        "independent_human_review": False,
        "source_examples_sha256": hashlib.sha256(
            args.examples.read_bytes()
        ).hexdigest(),
        "review_prompt_sha256": hashlib.sha256(
            (HERE / "prompts/review-label-v1.md").read_bytes()
        ).hexdigest(),
        "limitation": "Second-model review is fallible, not an independent human gold or proof of deployability.",
    }
    with (args.output / "review-manifest.json").open("x") as stream:
        json.dump(summary, stream, ensure_ascii=False, indent=2)
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
