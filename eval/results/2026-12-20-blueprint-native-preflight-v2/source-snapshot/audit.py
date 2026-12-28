"""Review every corpus candidate and validate available native reference targets."""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from blueprint_data import digest, validate_blueprint
from native_validate import install_terraform, native_check
from targets import paired_targets


def content_checks(row):
    """Deterministic checks supplement, never replace, semantic label review."""
    validate_blueprint(row["blueprint"], row["conversation"], row["input_files"])
    conversation = "\n".join(message["content"] for message in row["conversation"])
    if re.search(
        r"(?i)\b(?:DEEPSEEK_API_KEY|AWS_SECRET_ACCESS_KEY)\s*[=:]\s*\S+|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bsk-[A-Za-z0-9]{20,}\b",
        conversation + "\n" + "\n".join(row["input_files"].values()),
    ):
        raise ValueError("Possible credential material requires inspection")
    user_text = "\n".join(
        message["content"]
        for message in row["conversation"]
        if message["role"] == "user"
    )
    if re.search(
        r"(?i)\b(?:fact IDs?|JSON pointers?|blueprint schema|annotation task|ready flag)\b|/resources/\d+/(?:properties|type)",
        user_text,
    ):
        raise ValueError("Annotation metadata leaked into the user request")
    if row["blueprint"]["ready"] and (
        any(question["blocking"] for question in row["blueprint"]["questions"])
        or row["blueprint"]["conflicts"]
    ):
        raise ValueError("False-ready candidate")
    encoded_size = len(
        json.dumps(
            {key: row[key] for key in ("conversation", "input_files", "blueprint")},
            ensure_ascii=False,
        ).encode()
    )
    if encoded_size > 80_000:
        raise ValueError(
            "Record exceeds provisional 80KB context bound; tokenizer audit required"
        )
    return {
        "schema_and_quotes": "PASS",
        "credential_pattern_scan": "PASS",
        "annotation_metadata_scan": "PASS",
        "encoded_bytes": encoded_size,
        "tokenizer_length_audit": "NOT_RUN",
        "semantic_review": "machine_only",
    }


def audit_corpus(examples, seeds_path, output):
    output.mkdir(parents=True, exist_ok=False)
    rows = [json.loads(line) for line in examples.read_text().splitlines() if line]
    seeds = {
        row["id"]: row
        for row in (
            json.loads(line) for line in seeds_path.read_text().splitlines() if line
        )
    }
    cache_root = Path("/kaggle/temp/blueprint-native-tools")
    executable, setup_error = None, None
    try:
        executable = install_terraform(cache_root / "terraform")
        (output / "tool-provenance.json").write_text(
            (cache_root / "terraform/tool-provenance.json").read_text()
        )
    except Exception as error:  # noqa: BLE001 - keep labels reviewable if tool setup fails.
        setup_error = str(error)
    checks, candidates, rejected, target_issues = [], [], [], []
    native_cache, seen_prompts = {}, {}
    counts = Counter()
    for row in rows:
        case = {
            "id": row["id"],
            "seed_id": row["seed_id"],
            "family": row["family"],
            "machine_label_status": row["status"],
            "generation_target": "NOT_APPLICABLE",
            "final_review_status": "PENDING_AGENT_REVIEW",
        }
        try:
            if row["status"] != "MACHINE_REVIEW_ACCEPTED":
                raise ValueError("Candidate did not pass recorded semantic review")
            case.update(content_checks(row))
            if row["id"] in {item["id"] for item in candidates}:
                raise ValueError("Duplicate record ID")
            prompt_hash = digest(
                {"conversation": row["conversation"], "files": row["input_files"]}
            )
            if prompt_hash in seen_prompts:
                raise ValueError("Exact duplicate prompt: " + seen_prompts[prompt_hash])
            seen_prompts[prompt_hash] = row["id"]
            record = {
                **row,
                "split": "UNASSIGNED_PENDING_FINAL_AUDIT",
                "training_ready": False,
            }
            if row["blueprint"]["ready"]:
                try:
                    views = paired_targets(row, seeds[row["seed_id"]])
                    project = {
                        **views["generation"]["output"],
                        "validation": views["validation"],
                    }
                    project_hash = digest(project["files"])
                    if project_hash not in native_cache:
                        if executable is None:
                            raise ValueError(
                                "Native tools unavailable: " + str(setup_error)
                            )
                        result = native_check(
                            project,
                            row["blueprint"]["output_format"],
                            cache_root / "projects" / project_hash,
                            executable,
                            cache_root / "provider-cache",
                        )
                        native_cache[project_hash] = (result, project["files"])
                    result, formatted = native_cache[project_hash]
                    views["validation"] = result
                    case["generation_target"] = result["native_validate"]
                    (output / "native-checks").mkdir(exist_ok=True)
                    (output / "native-checks" / (project_hash + ".json")).write_text(
                        json.dumps(result, ensure_ascii=False, indent=2)
                    )
                    if result["native_validate"] != "PASS":
                        raise ValueError(
                            "Native reference target failed static validation"
                        )
                    for name in ("generation", "builder"):
                        views[name]["output"]["files"] = formatted
                    record["task_views"] = views
                    counts["native_reference_records"] += 1
                except (ValueError, KeyError, TypeError) as error:
                    case["generation_target"] = "WITHHELD"
                    case["generation_issue"] = str(error)
                    target_issues.append({"id": row["id"], "reason": str(error)})
            candidates.append(record)
            case["candidate_status"] = "PASSED_AUTOMATED_GATES_PENDING_FINAL_REVIEW"
            counts["intake_candidates"] += 1
            counts["language:" + row["language"]] += 1
            counts["scenario:" + row["scenario"]] += 1
            counts["format:" + row["blueprint"]["output_format"]] += 1
        except (ValueError, KeyError, TypeError) as error:
            case.update(candidate_status="QUARANTINED", reason=str(error))
            rejected.append({"id": row["id"], "reason": str(error)})
        checks.append(case)
    for name, records in (
        ("case-review.jsonl", checks),
        ("candidate-dataset.jsonl", candidates),
    ):
        (output / name).write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records)
        )
    summary = {
        "schema": "magi.blueprint-dataset-audit.v1",
        "status": "AUTOMATED_REVIEW_COMPLETE_FINAL_AGENT_REVIEW_REQUIRED",
        "total_reviewed_candidates": len(rows),
        "counts": dict(counts),
        "quarantined": rejected,
        "withheld_generation_targets": target_issues,
        "unique_native_projects": len(native_cache),
        "input_sha256": hashlib.sha256(examples.read_bytes()).hexdigest(),
        "seeds_sha256": hashlib.sha256(seeds_path.read_bytes()).hexdigest(),
        "tool_setup_error": setup_error,
        "independent_human_review": False,
        "training_ready": False,
        "benchmark_started": False,
        "remaining_gates": [
            "Inspect every final candidate and machine verdict; repair or remove failures",
            "Family/source/architecture near-duplicate joins and benchmark decontamination audit",
            "Tokenizer-specific context length and coverage review",
            "Freeze source-grouped splits and input/output hashes before benchmark",
        ],
    }
    (output / "dataset-audit.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2)
    )
    (output / "dataset-audit.md").write_text(
        "# Dataset automated review\n\n"
        + f"Reviewed {len(rows)} candidates; retained {len(candidates)} intake candidates and {counts['native_reference_records']} native reference records.\n\n"
        + "Final review, split freeze, model benchmarking and training are pending. Machine acceptance is not human gold; native static validation is not deployment evidence.\n"
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--examples", type=Path, required=True)
    parser.add_argument("--seeds", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    print(
        json.dumps(audit_corpus(arguments.examples, arguments.seeds, arguments.output)),
        flush=True,
    )
