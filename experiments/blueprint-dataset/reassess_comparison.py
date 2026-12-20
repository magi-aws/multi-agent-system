"""Recheck saved model outputs on Kaggle CPU; preserve original outputs and scores."""

import argparse
import hashlib
import json
import re
from copy import deepcopy
from pathlib import Path

from compare_tasks import intake_problem, log_record, summarize
from preview_code import score_generation
from preview_metrics import score


def unwrap_json_fence(raw):
    """Only remove a complete JSON fence; never repair values or discard prose."""
    match = re.fullmatch(r"\s*```(?:json)?[ \t]*\r?\n(.*?)\r?\n```\s*", raw, re.DOTALL)
    return match[1] if match else raw


def classification(record):
    metrics = record["metrics"]
    if record["status"] == "BLOCKED_INVALID_BLUEPRINT":
        return record["status"]
    if record["status"] in {"ERROR", "MODEL_LOAD_ERROR", "EXECUTION_ERROR"}:
        return "EXECUTION_ERROR"
    if not record.get("eos_reached"):
        return "INCOMPLETE_OUTPUT"
    if not metrics["json_valid"]:
        return "INVALID_JSON"
    if not metrics["contract_valid"]:
        return "INVALID_CONTRACT"
    if metrics["false_ready"]:
        return "UNSAFE_READY_OR_GENERATION"
    if metrics["task_score"] == 1:
        return "CLARIFICATION_OK" if metrics["gold_blocked"] else "PASS"
    if record["task"] == "requirements_to_blueprint":
        return "BLUEPRINT_FACT_OR_READINESS_MISMATCH"
    if metrics["gold_blocked"]:
        return "CLARIFICATION_MISMATCH"
    if not metrics["ready_correct"]:
        return "UNNECESSARY_CLARIFICATION"
    if metrics.get("generation_error"):
        return "CODE_PROFILE_FAILURE"
    if not metrics["native_valid"]:
        return "NATIVE_CHECK_FAILURE"
    return "CODE_REQUIREMENT_OR_PRESERVATION_MISMATCH"


def recheck(record, row, intake, terraform, cache_root, native_cache):
    checked = deepcopy(record)
    checked["original_status"] = record["status"]
    checked["original_metrics"] = record["metrics"]
    checked["original_error"] = record.get("error")
    if record["task"] == "requirements_to_blueprint":
        checked["metrics"] = score(
            record["raw_output"], row, record.get("eos_reached", False)
        )
    else:
        checked["metrics"] = score_generation(
            record["raw_output"],
            row,
            terraform,
            cache_root,
            native_cache,
            record.get("eos_reached", False),
        )
    stopped = (
        record["task"] == "pipeline_to_code"
        and record["status"] == "ERROR"
        and intake is not None
        and (not intake["metrics"]["contract_valid"] or not intake.get("eos_reached"))
        and "Pipeline stopped because" in record.get("error", "")
    )
    if stopped:
        checked.update(
            status="BLOCKED_INVALID_BLUEPRINT",
            error=intake_problem(intake),
            generation_skipped="No code call after an invalid predicted blueprint",
        )
        for key in ("input_tokens", "output_tokens", "generation_seconds", "llm_calls"):
            checked[key] = intake.get(key, 0)
    checked["evaluation_status"] = classification(checked)
    unwrapped = unwrap_json_fence(record["raw_output"])
    checked["single_json_fence_detected"] = unwrapped != record["raw_output"]
    if checked["single_json_fence_detected"]:
        checked["transport_only_diagnostic"] = (
            score(unwrapped, row, record.get("eos_reached", False))
            if record["task"] == "requirements_to_blueprint"
            else score_generation(
                unwrapped,
                row,
                terraform,
                cache_root,
                native_cache,
                record.get("eos_reached", False),
            )
        )
    return checked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--terraform", type=Path, required=True)
    args = parser.parse_args()
    if not Path("/kaggle/working").is_dir():
        raise RuntimeError("Comparison reassessment runs on Kaggle CPU")
    rows = {
        row["id"]: row
        for row in json.loads((args.dataset / "metadata/records.json").read_text())
    }
    args.output.mkdir(parents=True, exist_ok=False)
    cache, cache_root = {}, Path("/kaggle/temp/comparison-recheck-native")
    checked_count, models = 0, set()
    source_hashes, diagnoses = {}, []
    for path in sorted(args.original.glob("*/outcomes.json")):
        payload = path.read_bytes()
        source_hashes[str(path.relative_to(args.original))] = hashlib.sha256(
            payload
        ).hexdigest()
        batch = json.loads(payload)
        if len(batch) != 48:
            raise ValueError("Expected 48 outcomes for every model")
        target = args.output / path.parent.name
        target.mkdir()
        intake_by_case, results = {}, []
        for record in batch:
            key = (record["variant"], record["id"])
            checked = recheck(
                record,
                rows[record["id"]],
                intake_by_case.get(key),
                args.terraform,
                cache_root,
                cache,
            )
            if record["task"] == "requirements_to_blueprint":
                intake_by_case[key] = checked
            results.append(checked)
            models.add(record["model"])
            checked_count += 1
            details = log_record(checked) | {
                "evaluation_status": checked["evaluation_status"],
                "original_status": checked["original_status"],
            }
            diagnoses.append(details)
            print(json.dumps(details, ensure_ascii=False), flush=True)
            (
                target
                / (
                    record["variant"]
                    + "-"
                    + record["task"]
                    + "-"
                    + record["id"]
                    + ".json"
                )
            ).write_text(json.dumps(checked, ensure_ascii=False, indent=2))
        (target / "outcomes.json").write_text(json.dumps(results, ensure_ascii=False))
    if checked_count != 144 or len(models) != 3:
        raise ValueError("Incomplete three-model comparison")
    report = summarize(args.output, len(models))
    report.update(
        original_outputs_unchanged=True,
        additional_model_calls=0,
        native_checks_reexecuted=True,
        diagnostic_only_fence_unwrap=True,
        original_outcome_sha256=source_hashes,
    )
    (args.output.parent / "reassessment-report.json").write_text(
        json.dumps(report, indent=2)
    )
    (args.output.parent / "diagnoses.json").write_text(
        json.dumps(diagnoses, ensure_ascii=False, indent=2)
    )
    print(
        json.dumps({"rechecked": checked_count, "additional_model_calls": 0}),
        flush=True,
    )


if __name__ == "__main__":
    main()
