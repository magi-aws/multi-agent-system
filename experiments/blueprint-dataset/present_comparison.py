"""Publish readable diagnostics from verified outcomes without new model/native calls."""

import argparse
import csv
import hashlib
import html
import json
import shutil
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from compare_tasks import log_record, summarize
from reassess_comparison import classification


def ledger(rows):
    return {
        (row["model"], row["variant"], row["task"], row["id"]): json.dumps(
            {
                key: row.get(key)
                for key in (
                    "raw_output",
                    "metrics",
                    "original_metrics",
                    "input_tokens",
                    "output_tokens",
                    "generation_seconds",
                    "pipeline_seconds",
                    "llm_calls",
                )
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        for row in rows
    }


def present(source, destination):
    shutil.copytree(source, destination)
    original_ledger, after, diagnoses = {}, [], []
    for path in sorted((destination / "evaluation").glob("*/outcomes.json")):
        rows = json.loads(path.read_text())
        original_ledger.update(ledger(rows))
        updated = []
        for row in rows:
            checked = {**row, "evaluation_status": classification(row)}
            checked["previous_evaluation_status"] = row["evaluation_status"]
            updated.append(checked)
            after.append(checked)
            name = (
                checked["variant"]
                + "-"
                + checked["task"]
                + "-"
                + checked["id"]
                + ".json"
            )
            (path.parent / name).write_text(
                json.dumps(checked, ensure_ascii=False, indent=2)
            )
            diagnoses.append(
                log_record(checked)
                | {
                    "evaluation_status": checked["evaluation_status"],
                    "original_status": checked["original_status"],
                }
            )
        path.write_text(json.dumps(updated, ensure_ascii=False))
    if (
        len(after) != 144
        or len(ledger(after)) != 144
        or original_ledger != ledger(after)
    ):
        raise ValueError(
            "Presentation must preserve all 144 raw outputs, metrics and costs"
        )
    summarize(destination / "evaluation", 3)
    (destination / "diagnoses.json").write_text(
        json.dumps(diagnoses, ensure_ascii=False, indent=2)
    )
    grouped = defaultdict(list)
    for row in after:
        grouped[(row["model"], row["variant"], row["task"])].append(row)
    stages = []
    categories = sorted({row["evaluation_status"] for row in after})
    for (model, variant, task), rows in sorted(grouped.items()):
        counts = Counter(row["evaluation_status"] for row in rows)
        stages.append(
            {
                "model": model,
                "variant": variant,
                "task": task,
                "cases": len(rows),
                **{key: counts[key] for key in categories},
            }
        )
    with (destination / "diagnostic-summary.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as stream:
        writer = csv.DictWriter(stream, fieldnames=list(stages[0]))
        writer.writeheader()
        writer.writerows(stages)
    summary = {
        "scope": "development_preview_only",
        "records": 144,
        "metrics_and_raw_outputs_unchanged": True,
        "additional_model_calls": 0,
        "additional_native_runs_in_this_presentation": 0,
        "native_revalidation_source": "phanmnhtn/magi-aws-comparison-review-20261220/1",
        "gpu_source": "phanmnhtn/magi-aws-blueprint-model-preview-20261220/1",
        "classification_counts": dict(
            Counter(row["evaluation_status"] for row in after)
        ),
        "presentation_corrections": sum(
            row["evaluation_status"] != row["previous_evaluation_status"]
            for row in after
        ),
        "selection_allowed": False,
        "training_started": False,
    }
    (destination / "presentation-report.json").write_text(json.dumps(summary, indent=2))
    readme = """# Kết quả thử ba model — chưa chọn model fine-tune

Xem aggregate.csv để so ba hướng chính, summary.csv theo từng hướng,
per-case.csv cho từng ca và diagnostic-summary.csv để phân biệt lỗi.
comparison-results.zip giữ raw outputs và logs kiểm tra. Các metric và token/time
giữ nguyên từ lượt Kaggle đã chạy; bước này chỉ trình bày/phân loại kết quả.

Ba hướng: yêu cầu → blueprint; yêu cầu → code trực tiếp; gold blueprint → code.
Mỗi hướng chiếm 1/3 điểm. Pipeline dùng blueprint model thực sự sinh được báo
riêng, không thay bằng gold. Hai prompt variants: instruction/schema và few-shot.

Có 8 mẫu preview; 0001/0002 làm ví dụ và bị loại khỏi scoring trong cả hai variants.
Mỗi cấu hình chỉ còn 6 ca, hai family VPC/S3; positive generation scoring chỉ S3.
Đây là development preview, không đủ để chốt model hoặc train LoRA.

31 ERROR trong log GPU cũ đều là pipeline dừng vì blueprint invalid/incomplete.
Bảng mới ghi BLOCKED_INVALID_BLUEPRINT với lý do gốc; điểm các ca đó vẫn là 0.
INVALID_JSON/INVALID_CONTRACT là lỗi output; CLARIFICATION_MISMATCH là hỏi lại
sai/thiếu; NATIVE_CHECK_FAILURE chỉ dùng khi một ca cần code không đạt native.
Ca blocked hợp lệ có native_status NOT_APPLICABLE_BLOCKED, không phải native fail.
Một code qua native vẫn có thể sai ý nghĩa: ví dụ dùng Disabled thay Suspended.
Native checks là static, chưa deploy AWS. Code-profile limitations được giữ rõ.

Thử bỏ đúng một JSON fence chỉ là diagnostic; không đổi điểm strict và không
chạy bù pipeline bằng blueprint đã sửa. CSV có cả false-ready, parse/contract
errors, native results, coverage, token/time và VRAM. Invalid outputs không
được xem là an toàn chỉ vì không đọc được cờ ready.
"""
    (destination / "README.md").write_text(readme)
    table = (
        "<table><thead><tr>"
        + "".join("<th>" + html.escape(key) + "</th>" for key in stages[0])
        + "</tr></thead><tbody>"
    )
    for row in stages:
        table += (
            "<tr>"
            + "".join(
                "<td>" + html.escape(str(value)) + "</td>" for value in row.values()
            )
            + "</tr>"
        )
    (destination / "diagnostics.html").write_text(
        "<!doctype html><meta charset='utf-8'><title>Chẩn đoán kết quả model</title>"
        "<style>body{font:15px system-ui;margin:24px}table{border-collapse:collapse}th,td{border:1px solid #ccd;padding:7px;text-align:left}thead{background:#eef}</style>"
        "<h1>Ba model, ba hướng và pipeline</h1><p>Development preview, chưa chọn model fine-tune. "
        "Các ca hỏi lại sai được tách khỏi lỗi native; xem README và per-case.csv.</p>"
        + table
        + "</tbody></table>"
    )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not Path("/kaggle/working").is_dir():
        raise RuntimeError("Materialize the comparison report on Kaggle CPU")
    summary = present(args.source, args.output)
    hashes = {
        str(path.relative_to(args.output)): hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        for path in sorted(args.output.rglob("*"))
        if path.is_file()
    }
    (args.output / "content-manifest.json").write_text(json.dumps(hashes, indent=2))
    with zipfile.ZipFile(
        args.output.parent / "comparison-results.zip", "x", zipfile.ZIP_DEFLATED
    ) as archive:
        for path in sorted(args.output.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(args.output))
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
