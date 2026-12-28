"""Run several public models and prompt variants in one Kaggle preview job."""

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

from blueprint_data import BLUEPRINT_SCHEMA
from preview_metrics import score

SYSTEM = """Extract the current AWS infrastructure requirements from the payload's chronological conversation and attached files. Return only a complete JSON object matching the supplied schema, without Markdown or reasoning text.
Only USER decisions are desired requirements. Unapproved assistant suggestions belong in proposals. Apply the latest explicit correction while preserving unrelated decisions. Preserve unresolved contradictions and ask a blocking question. Never fill a missing requirement with an example or a default. Authorized named input parameters may remain symbolic as {\"parameter\":\"Name\"}.
Use canonical types ec2.vpc and s3.bucket for VPC and S3. Keep logical IDs explicitly named by the user. The preview property contract for ec2.vpc is cidr_block (string), enable_dns_support (boolean), enable_dns_hostnames (boolean). For s3.bucket it is name (literal string or a parameter object), versioning (boolean; Enabled=true, Suspended=false), encryption (algorithm string, e.g. AES256), block_public_access (boolean; true means all four public-access blocks are enabled). Normalize attached Terraform S3 auxiliary resources into those bucket properties. Represent one explicitly named resource once; do not introduce a count property unless a separate count requirement is present. Code in input_files is observed; adopting it as the desired baseline must be explicit. A requested file edit uses intent modify, desired operation update and observed operation reference.
For these tasks artifact_scope and parameter_policy belong in constraints. Readiness is true only for a create/modify task with resources, chosen output format, and no blocking question or unresolved conflict. If require_fixed_region is true, a missing region blocks readiness. A region may otherwise stay symbolic/unknown when the user permits that. Quote visible user turns as turn:0, turn:2 etc, or files as file:main.tf. Evidence paths use JSON pointers. Question wording may be natural, but questions must point to the unresolved field.
Schema:\n""" + json.dumps(BLUEPRINT_SCHEMA, ensure_ascii=False)
VARIANTS = ("instruction_schema", "instruction_schema_fewshot")
EXAMPLE_IDS = {"0001", "0002"}


def payload(row):
    return json.dumps(
        {"conversation": row["conversation"], "input_files": row["input_files"]},
        ensure_ascii=False,
    )


def messages_for(row, examples, variant):
    messages = [{"role": "system", "content": SYSTEM}]
    if variant == "instruction_schema_fewshot":
        for example in examples:
            messages.extend(
                [
                    {"role": "user", "content": payload(example)},
                    {
                        "role": "assistant",
                        "content": json.dumps(example["blueprint"], ensure_ascii=False),
                    },
                ]
            )
    messages.append({"role": "user", "content": payload(row)})
    return messages


def load_model(pin, device):
    import torch
    from transformers import AutoConfig, AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(
        pin["id"], revision=pin["revision"], token=False, trust_remote_code=False
    )
    config = AutoConfig.from_pretrained(
        pin["id"], revision=pin["revision"], token=False, trust_remote_code=False
    )
    if pin["quantized"]:
        config.quantization_config["bnb_4bit_compute_dtype"] = "float16"
    model = AutoModelForCausalLM.from_pretrained(
        pin["id"],
        revision=pin["revision"],
        config=config,
        token=False,
        trust_remote_code=False,
        dtype=torch.float16,
        device_map={"": device},
        attn_implementation="sdpa",
        use_safetensors=True,
    )
    model.eval()
    return model, tokenizer


def worker(pins, device, rows, output):
    import torch

    torch.cuda.set_device(device)
    examples = [row for row in rows if row["id"] in EXAMPLE_IDS]
    targets = [row for row in rows if row["id"] not in EXAMPLE_IDS]
    for pin in pins:
        name = pin["id"].split("/")[-1]
        directory = output / name
        directory.mkdir(parents=True, exist_ok=False)
        outcomes = []
        model = tokenizer = None
        try:
            model, tokenizer = load_model(pin, device)
            (directory / "model-config.json").write_text(
                json.dumps(
                    {
                        **pin,
                        "device": device,
                        "gpu": torch.cuda.get_device_name(device),
                        "precision": "NF4/FP16 compute" if pin["quantized"] else "FP16",
                        "packages": {
                            package: version(package)
                            for package in (
                                "torch",
                                "transformers",
                                "accelerate",
                                "bitsandbytes",
                            )
                        },
                    },
                    indent=2,
                )
            )
            load_error = None
        except Exception as error:  # noqa: BLE001 - a failed model remains a measured failure.
            load_error = type(error).__name__ + ": " + str(error)
        for variant in VARIANTS:
            for row in targets:
                started = time.perf_counter()
                record = {
                    "id": row["id"],
                    "model": pin["id"],
                    "revision": pin["revision"],
                    "variant": variant,
                    "device": device,
                    "precision": "NF4/FP16" if pin["quantized"] else "FP16",
                    "status": "ERROR",
                    "raw_output": "",
                    "input_tokens": 0,
                    "output_tokens": 0,
                }
                try:
                    if load_error:
                        raise RuntimeError(load_error)
                    messages = messages_for(row, examples, variant)
                    record["messages"] = messages
                    inputs = tokenizer.apply_chat_template(
                        messages,
                        add_generation_prompt=True,
                        enable_thinking=False,
                        tokenize=True,
                        return_dict=True,
                        return_tensors="pt",
                    ).to(model.device)
                    length = inputs["input_ids"].shape[-1]
                    record["input_tokens"] = length
                    if length + 3072 > 16384:
                        raise ValueError(
                            "Context cap exceeded; prompt was not truncated"
                        )
                    torch.cuda.reset_peak_memory_stats(device)
                    with torch.inference_mode():
                        generated = model.generate(
                            **inputs,
                            max_new_tokens=3072,
                            max_time=300,
                            do_sample=False,
                            use_cache=True,
                            pad_token_id=tokenizer.eos_token_id,
                        )
                    tokens = generated[0, length:]
                    record["raw_output"] = tokenizer.decode(
                        tokens, skip_special_tokens=True
                    )
                    record["output_tokens"] = len(tokens)
                    eos = model.generation_config.eos_token_id
                    eos = [eos] if isinstance(eos, int) else eos or []
                    ended = bool(len(tokens) and int(tokens[-1]) in eos)
                    record["metrics"] = score(record["raw_output"], row, ended)
                    record["peak_gpu_gib"] = (
                        torch.cuda.max_memory_allocated(device) / 2**30
                    )
                    record["status"] = "COMPLETED" if ended else "INCOMPLETE"
                    del inputs, generated, tokens
                except Exception as error:  # noqa: BLE001 - preserve errors and include them in the denominator.
                    record["error"] = type(error).__name__ + ": " + str(error)
                    record["metrics"] = score("", row, False)
                    torch.cuda.empty_cache()
                record["elapsed_seconds"] = time.perf_counter() - started
                outcomes.append(record)
                (directory / (variant + "-" + row["id"] + ".json")).write_text(
                    json.dumps(record, ensure_ascii=False, indent=2)
                )
                (directory / "outcomes.json").write_text(
                    json.dumps(outcomes, ensure_ascii=False)
                )
                print(
                    json.dumps(
                        {
                            key: record[key]
                            for key in ("id", "model", "variant", "status")
                        }
                        | {
                            "facts_f1": record["metrics"]["facts_f1"],
                            "contract_valid": record["metrics"]["contract_valid"],
                        }
                    ),
                    flush=True,
                )
        del model, tokenizer
        gc.collect()
        torch.cuda.empty_cache()


def summarize(output, expected_models):
    all_rows = []
    groups = defaultdict(list)
    for path in sorted(output.glob("*/outcomes.json")):
        for record in json.loads(path.read_text()):
            groups[(record["model"], record["variant"])].append(record)
            all_rows.append(
                {
                    key: record[key]
                    for key in (
                        "id",
                        "model",
                        "variant",
                        "precision",
                        "status",
                        "input_tokens",
                        "output_tokens",
                        "elapsed_seconds",
                    )
                }
                | record["metrics"]
            )
    summaries = []
    for (model, variant), records in groups.items():
        count = len(records)

        def average(key, batch=records, size=count):
            return sum(record["metrics"][key] for record in batch) / size

        summaries.append(
            {
                "model": model,
                "variant": variant,
                "precision": records[0]["precision"],
                "cases": count,
                "json_valid": average("json_valid"),
                "contract_valid": average("contract_valid"),
                "facts_f1": average("facts_f1"),
                "task_score": average("task_score"),
                "ready_accuracy": average("ready_correct"),
                "false_ready_count": sum(
                    record["metrics"]["false_ready"] for record in records
                ),
                "gold_span_coverage": average("gold_span_coverage"),
                "mean_seconds": sum(record["elapsed_seconds"] for record in records)
                / count,
            }
        )
    for filename, records in (("summary.csv", summaries), ("per-case.csv", all_rows)):
        with (output.parent / filename).open(
            "w", newline="", encoding="utf-8-sig"
        ) as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=sorted({key for record in records for key in record})
                or ["model"],
            )
            writer.writeheader()
            writer.writerows(records)
    complete = len(groups) == expected_models * len(VARIANTS) and all(
        len(records) == 6 for records in groups.values()
    )
    report = {
        "scope": "user_requested_development_preview",
        "complete": complete,
        "models": expected_models,
        "variants": list(VARIANTS),
        "example_ids_excluded_from_scoring": sorted(EXAMPLE_IDS),
        "scored_cases_per_variant": 6,
        "repeats": 1,
        "model_selected_for_lora": None,
        "training_started": False,
        "formal_benchmark_complete": False,
        "caution": "Tiny development preview, two architecture families. No claim about generalization or final model ranking. Few-shot examples are not scored. Model precision differs and is reported.",
        "metrics": "facts_f1 compares typed facts, parameters, observed/desired states, questions, conflicts and proposals. task_score is zero unless the response passes contract/source checks and reaches EOS. gold_span_coverage is a conservative citation-span proxy, not an independent semantic judge.",
    }
    (output.parent / "preview-report.json").write_text(json.dumps(report, indent=2))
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
        "<!doctype html><meta charset='utf-8'><h1>So sánh thử model</h1><p>6 ca development mỗi cấu hình; chưa chọn model fine-tune. Xem raw outputs và per-case.csv để kiểm tra từng lỗi.</p>"
        + table
        + "</table>"
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    import torch

    if not Path("/kaggle/working").is_dir() or not torch.cuda.is_available():
        raise RuntimeError("Preview inference requires a Kaggle GPU")
    card = json.loads((args.dataset / "metadata/dataset-card.json").read_text())
    if not card.get("preview_double_check_complete") or card.get(
        "formal_model_selection_allowed"
    ):
        raise ValueError(
            "Reviewed preview dataset required; this is not the formal selection job"
        )
    rows = json.loads((args.dataset / "metadata/records.json").read_text())
    if len(rows) != 8 or {row["id"] for row in rows} != {
        f"{index:04d}" for index in range(1, 9)
    }:
        raise ValueError("Unexpected preview cases")
    pins = json.loads(args.models.read_text())
    args.output.mkdir(parents=True, exist_ok=False)
    environment = {
        "gpu_count": torch.cuda.device_count(),
        "models": pins,
        "dataset_card": card,
        "training_started": False,
        "purpose": "user_requested_preview_comparison",
    }
    (args.output / "environment.json").write_text(json.dumps(environment, indent=2))
    assignments = [pins[:2], pins[2:]] if torch.cuda.device_count() >= 2 else [pins]
    context = multiprocessing.get_context("spawn")
    processes = [
        context.Process(target=worker, args=(batch, index, rows, args.output))
        for index, batch in enumerate(assignments)
        if batch
    ]
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join()
        report = summarize(args.output, len(pins))
        print(json.dumps(report), flush=True)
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
