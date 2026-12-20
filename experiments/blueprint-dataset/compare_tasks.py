"""One Kaggle run: requirements→blueprint, requirements→code, blueprint→code, pipeline."""

import argparse
import csv
import gc
import html
import json
import multiprocessing
import time
import zipfile
from collections import defaultdict
from importlib.metadata import version
from pathlib import Path

from generation_prompts import code_messages
from preview_code import score_generation
from preview_compare import EXAMPLE_IDS, VARIANTS, load_model, messages_for
from preview_metrics import score

TASKS = (
    "requirements_to_blueprint",
    "requirements_to_code",
    "blueprint_to_code",
    "pipeline_to_code",
)


def intake_problem(intake):
    if intake is None:
        return "No intake result"
    metrics = intake["metrics"]
    return (
        metrics.get("parse_error")
        or metrics.get("contract_error")
        or intake.get("error")
        or (
            "Blueprint completion did not reach EOS"
            if not intake.get("eos_reached")
            else None
        )
        or "Predicted blueprint failed validation"
    )


def log_record(record):
    metrics = record["metrics"]
    native = (
        "NOT_APPLICABLE_BLOCKED"
        if metrics["gold_blocked"]
        else (
            "PASS"
            if metrics.get("native_valid")
            else "FAIL"
            if metrics.get("native_check")
            else "NOT_RUN"
        )
    )
    return {
        **{key: record[key] for key in ("id", "model", "variant", "task", "status")},
        "score": metrics["task_score"],
        "contract_valid": metrics["contract_valid"],
        "native_status": native
        if record["task"] != "requirements_to_blueprint"
        else None,
        "failure_reason": (
            record.get("error")
            or metrics.get("parse_error")
            or metrics.get("contract_error")
            or metrics.get("generation_error")
        ),
    }


def generate(model, tokenizer, messages, device):
    import torch

    started = time.perf_counter()
    inputs = tokenizer.apply_chat_template(
        messages,
        add_generation_prompt=True,
        enable_thinking=False,
        tokenize=True,
        return_dict=True,
        return_tensors="pt",
    ).to(model.device)
    length = inputs["input_ids"].shape[-1]
    if length + 3072 > 16384:
        raise ValueError("Context cap exceeded; inputs were not truncated")
    torch.cuda.reset_peak_memory_stats(device)
    with torch.inference_mode():
        output = model.generate(
            **inputs,
            max_new_tokens=3072,
            max_time=300,
            do_sample=False,
            use_cache=True,
            pad_token_id=tokenizer.eos_token_id,
        )
    tokens = output[0, length:]
    eos = model.generation_config.eos_token_id
    eos = [eos] if isinstance(eos, int) else eos or []
    return {
        "raw_output": tokenizer.decode(tokens, skip_special_tokens=True),
        "input_tokens": length,
        "output_tokens": len(tokens),
        "eos_reached": bool(len(tokens) and int(tokens[-1]) in eos),
        "generation_seconds": time.perf_counter() - started,
        "peak_gpu_gib": torch.cuda.max_memory_allocated(device) / 2**30,
    }


def worker(pins, device, rows, output, terraform):
    import torch

    torch.cuda.set_device(device)
    examples = [row for row in rows if row["id"] in EXAMPLE_IDS]
    targets = [row for row in rows if row["id"] not in EXAMPLE_IDS]
    native_cache = {}
    cache_root = Path("/kaggle/temp") / ("preview-native-" + str(device))
    for pin in pins:
        directory = output / pin["id"].split("/")[-1]
        directory.mkdir(parents=True, exist_ok=False)
        outcomes = []
        model = tokenizer = None
        started = time.perf_counter()
        try:
            model, tokenizer = load_model(pin, device)
            load_error = None
        except Exception as error:  # noqa: BLE001 - loading failures remain in the denominator.
            load_error = type(error).__name__ + ": " + str(error)
        config = {
            **pin,
            "device": device,
            "gpu": torch.cuda.get_device_name(device),
            "precision": "NF4/FP16" if pin["quantized"] else "FP16",
            "load_seconds": time.perf_counter() - started,
            "load_error": load_error,
            "packages": {
                name: version(name)
                for name in (
                    "torch",
                    "transformers",
                    "accelerate",
                    "bitsandbytes",
                    "cfn-lint",
                )
            },
        }
        (directory / "model-config.json").write_text(json.dumps(config, indent=2))
        for variant in VARIANTS:
            for row in targets:
                intake = None
                for task in TASKS:
                    record = {
                        "id": row["id"],
                        "model": pin["id"],
                        "revision": pin["revision"],
                        "variant": variant,
                        "task": task,
                        "precision": config["precision"],
                        "status": "ERROR",
                        "raw_output": "",
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "generation_seconds": 0.0,
                        "llm_calls": 0,
                    }
                    started = time.perf_counter()
                    try:
                        if load_error:
                            raise RuntimeError(load_error)
                        if task == "pipeline_to_code":
                            if (
                                intake is None
                                or not intake["metrics"]["contract_valid"]
                                or not intake.get("eos_reached")
                            ):
                                record.update(
                                    status="BLOCKED_INVALID_BLUEPRINT",
                                    error=intake_problem(intake),
                                    generation_skipped="No code call after an invalid predicted blueprint",
                                    metrics=score_generation(
                                        "",
                                        row,
                                        terraform,
                                        cache_root,
                                        native_cache,
                                        False,
                                    ),
                                )
                                predicted = None
                            else:
                                predicted = json.loads(intake["raw_output"])
                            if predicted is not None and not predicted["ready"]:
                                proxy = {
                                    "status": "needs_clarification",
                                    "files": {},
                                    "questions": predicted["questions"],
                                    "deployment_context": {
                                        "region": predicted["region"]
                                    },
                                }
                                record.update(
                                    raw_output=json.dumps(proxy, ensure_ascii=False),
                                    eos_reached=True,
                                    status="BLOCKED_BY_INTAKE",
                                )
                                record["metrics"] = score_generation(
                                    record["raw_output"],
                                    row,
                                    terraform,
                                    cache_root,
                                    native_cache,
                                )
                                record["generation_skipped"] = (
                                    "Predicted blueprint is not ready"
                                )
                            elif predicted is not None:
                                record["messages"] = code_messages(
                                    row, examples, variant, task, predicted
                                )
                        elif task == "requirements_to_blueprint":
                            record["messages"] = messages_for(row, examples, variant)
                        else:
                            record["messages"] = code_messages(
                                row, examples, variant, task
                            )
                        if "metrics" not in record:
                            generated = generate(
                                model, tokenizer, record["messages"], device
                            )
                            record.update(
                                generated,
                                status="COMPLETED"
                                if generated["eos_reached"]
                                else "INCOMPLETE",
                                llm_calls=1,
                            )
                            checked = time.perf_counter()
                            if task == "requirements_to_blueprint":
                                record["metrics"] = score(
                                    record["raw_output"], row, record["eos_reached"]
                                )
                            else:
                                record["metrics"] = score_generation(
                                    record["raw_output"],
                                    row,
                                    terraform,
                                    cache_root,
                                    native_cache,
                                    record["eos_reached"],
                                )
                            record["validation_seconds"] = time.perf_counter() - checked
                    except Exception as error:  # noqa: BLE001 - preserve raw failures; never repair using gold.
                        record["error"] = type(error).__name__ + ": " + str(error)
                        record["status"] = (
                            "MODEL_LOAD_ERROR" if load_error else "EXECUTION_ERROR"
                        )
                        record["metrics"] = (
                            score("", row, False)
                            if task == "requirements_to_blueprint"
                            else score_generation(
                                "", row, terraform, cache_root, native_cache, False
                            )
                        )
                        torch.cuda.empty_cache()
                    record["pipeline_seconds"] = time.perf_counter() - started
                    if task == "pipeline_to_code" and intake is not None:
                        for key in (
                            "input_tokens",
                            "output_tokens",
                            "generation_seconds",
                            "llm_calls",
                        ):
                            record[key] += intake[key]
                        record["pipeline_seconds"] += intake["pipeline_seconds"]
                        record["peak_gpu_gib"] = max(
                            record.get("peak_gpu_gib", 0), intake.get("peak_gpu_gib", 0)
                        )
                    if task == "requirements_to_blueprint":
                        intake = record
                    outcomes.append(record)
                    (
                        directory / (variant + "-" + task + "-" + row["id"] + ".json")
                    ).write_text(json.dumps(record, ensure_ascii=False, indent=2))
                    (directory / "outcomes.json").write_text(
                        json.dumps(outcomes, ensure_ascii=False)
                    )
                    print(json.dumps(log_record(record)), flush=True)
        del model, tokenizer
        gc.collect()
        torch.cuda.empty_cache()


def summarize(output, model_count):
    groups, flat = defaultdict(list), []
    for path in sorted(output.glob("*/outcomes.json")):
        for record in json.loads(path.read_text()):
            groups[(record["model"], record["variant"], record["task"])].append(record)
            flat.append(
                {
                    key: record.get(key)
                    for key in (
                        "id",
                        "model",
                        "variant",
                        "task",
                        "precision",
                        "status",
                        "original_status",
                        "evaluation_status",
                        "input_tokens",
                        "output_tokens",
                        "generation_seconds",
                        "pipeline_seconds",
                        "validation_seconds",
                        "peak_gpu_gib",
                        "llm_calls",
                        "single_json_fence_detected",
                        "error",
                    )
                }
                | {
                    key: value
                    for key, value in record["metrics"].items()
                    if not isinstance(value, (dict, list))
                }
            )
    summaries = []
    for (model, variant, task), batch in groups.items():
        ready = [row for row in batch if not row["metrics"]["gold_blocked"]]

        def average(key, rows=batch):
            return (
                sum(row["metrics"].get(key, 0) for row in rows) / len(rows)
                if rows
                else None
            )

        summaries.append(
            {
                "model": model,
                "variant": variant,
                "task": task,
                "precision": batch[0]["precision"],
                "cases": len(batch),
                "json_valid": average("json_valid"),
                "contract_valid": average("contract_valid"),
                "task_score": average("task_score"),
                "fact_f1_intake": average("facts_f1")
                if task == "requirements_to_blueprint"
                else None,
                "native_pass_ready": average("native_valid", ready)
                if task != "requirements_to_blueprint"
                else None,
                "explicit_coverage_ready": average("requirement_coverage", ready)
                if task != "requirements_to_blueprint"
                else None,
                "code_success_ready": average("code_success", ready)
                if task != "requirements_to_blueprint"
                else None,
                "false_ready_count": sum(
                    row["metrics"]["false_ready"] for row in batch
                ),
                "ready_accuracy": average("ready_correct"),
                "invalid_json_count": sum(
                    not row["metrics"]["json_valid"] for row in batch
                ),
                "invalid_contract_count": sum(
                    row["metrics"]["json_valid"]
                    and not row["metrics"]["contract_valid"]
                    for row in batch
                ),
                "blocked_invalid_blueprint_count": sum(
                    row["status"] == "BLOCKED_INVALID_BLUEPRINT" for row in batch
                ),
                "execution_error_count": sum(
                    row["status"] in {"ERROR", "EXECUTION_ERROR", "MODEL_LOAD_ERROR"}
                    for row in batch
                ),
                "mean_generation_seconds": sum(
                    row["generation_seconds"] for row in batch
                )
                / len(batch),
                "mean_input_tokens": sum(row["input_tokens"] for row in batch)
                / len(batch),
                "mean_output_tokens": sum(row["output_tokens"] for row in batch)
                / len(batch),
                "peak_gpu_gib": max(row.get("peak_gpu_gib", 0) for row in batch),
                "mean_pipeline_seconds": sum(row["pipeline_seconds"] for row in batch)
                / len(batch),
            }
        )
    aggregates = []
    for model, variant in sorted({(row["model"], row["variant"]) for row in summaries}):
        main = [
            row
            for row in summaries
            if row["model"] == model
            and row["variant"] == variant
            and row["task"] != "pipeline_to_code"
        ]
        aggregates.append(
            {
                "model": model,
                "variant": variant,
                "main_tasks_completed": len(main),
                "equal_weight_three_task_preview_score": sum(
                    row["task_score"] for row in main
                )
                / 3,
                "false_ready_total": sum(row["false_ready_count"] for row in main),
                "eligible_for_final_selection": False,
            }
        )
    for name, rows in (
        ("summary.csv", summaries),
        ("per-case.csv", flat),
        ("aggregate.csv", aggregates),
    ):
        with (output.parent / name).open(
            "w", newline="", encoding="utf-8-sig"
        ) as stream:
            fields = (
                list(rows[0])
                if name != "per-case.csv" and rows
                else sorted({key for row in rows for key in row})
            )
            writer = csv.DictWriter(stream, fieldnames=fields or ["model"])
            writer.writeheader()
            writer.writerows(rows)
    complete = len(groups) == model_count * len(VARIANTS) * len(TASKS) and all(
        len(rows) == 6 for rows in groups.values()
    )
    report = {
        "scope": "user_requested_development_preview",
        "complete": complete,
        "models": model_count,
        "variants": list(VARIANTS),
        "tasks": list(TASKS),
        "examples_excluded_from_scoring": sorted(EXAMPLE_IDS),
        "cases_per_configuration": 6,
        "maximum_scored_rows": model_count * 2 * 4 * 6,
        "main_task_weights": {
            task: 1 / 3 for task in TASKS if task != "pipeline_to_code"
        },
        "selection_allowed": False,
        "training_started": False,
        "formal_benchmark_complete": False,
        "deployment_checks": "NOT_RUN",
        "notes": "Small development preview with VPC/S3 only, not final model selection. Code coverage checks explicit resource properties and authorized parameters under the declared self-contained provider profile; arbitrary equivalent programs are not fully resolved. Native checks are static, not AWS deployment. Pipeline rows use the actual predicted blueprint, never gold replacement. Generation time excludes validator time; pipeline cost includes intake where applicable.",
    }
    (output.parent / "preview-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2)
    )
    table = (
        "<table border='1'><tr>"
        + "".join(
            "<th>" + html.escape(key) + "</th>"
            for key in (summaries[0] if summaries else {"model": ""})
        )
        + "</tr>"
    )
    for row in summaries:
        table += (
            "<tr>"
            + "".join(
                "<td>" + html.escape(str(value)) + "</td>" for value in row.values()
            )
            + "</tr>"
        )
    (output.parent / "comparison.html").write_text(
        "<!doctype html><meta charset='utf-8'><h1>So sánh 3 hướng + pipeline</h1><p>6 ca development mỗi cấu hình. Chưa chọn model fine-tune. Xem raw outputs và per-case.csv.</p>"
        + table
        + "</table>"
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--terraform", type=Path, required=True)
    args = parser.parse_args()
    import torch

    if not Path("/kaggle/working").is_dir() or not torch.cuda.is_available():
        raise RuntimeError("The comparison runs on Kaggle GPU")
    card = json.loads((args.dataset / "metadata/dataset-card.json").read_text())
    if not card.get("preview_double_check_complete") or card.get(
        "formal_model_selection_allowed"
    ):
        raise ValueError("A reviewed development preview is required")
    rows = json.loads((args.dataset / "metadata/records.json").read_text())
    if len(rows) != 8:
        raise ValueError("Unexpected preview size")
    pins = json.loads(args.models.read_text())
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "environment.json").write_text(
        json.dumps(
            {
                "models": pins,
                "gpu_count": torch.cuda.device_count(),
                "dataset_card": card,
                "purpose": "three_task_preview_comparison",
                "training_started": False,
            },
            indent=2,
        )
    )
    batches = [pins[:2], pins[2:]] if torch.cuda.device_count() >= 2 else [pins]
    context = multiprocessing.get_context("spawn")
    processes = [
        context.Process(
            target=worker, args=(batch, device, rows, args.output, args.terraform)
        )
        for device, batch in enumerate(batches)
        if batch
    ]
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join()
        print(json.dumps(summarize(args.output, len(pins))), flush=True)
    finally:
        with zipfile.ZipFile(
            args.output.parent / "evaluation.zip", "x", zipfile.ZIP_DEFLATED
        ) as archive:
            for path in sorted(args.output.rglob("*")):
                if path.is_file():
                    archive.write(
                        path, Path("evaluation") / path.relative_to(args.output)
                    )


if __name__ == "__main__":
    main()
