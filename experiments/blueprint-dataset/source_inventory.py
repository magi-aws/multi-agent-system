"""Materialize a readable, explicitly unannotated source bank on Kaggle CPU."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import blueprint_data
from collect import acceptable
from recheck import generation_context_issues


def inventory(seeds, output):
    output.mkdir(parents=True, exist_ok=False)
    entries, audits = [], []
    for seed in seeds:
        if len(seed["files"]) != 1:
            raise ValueError(
                "The collected bank currently contains single source files"
            )
        filename, code = next(iter(seed["files"].items()))
        if Path(filename).name != filename or Path(seed["id"]).name != seed["id"]:
            raise ValueError("Unsafe source path")
        if (
            hashlib.sha256(code.encode()).hexdigest()
            != seed["provenance"]["source_code_sha256"]
        ):
            raise ValueError("Source code checksum mismatch")
        parsed, fingerprint = acceptable(code, seed["source_format"], set())
        if fingerprint != seed["fingerprint"]:
            raise ValueError("Parsed source fingerprint changed")
        issues = generation_context_issues(seed, blueprint_data)
        request = seed.get("source_request")
        text = (
            "\n\n".join(request[key] for key in ("instruction", "input"))
            if request
            else ""
        )
        target = output / "code" / seed["id"] / filename
        target.parent.mkdir(parents=True)
        target.write_text(code)
        if request:
            target = output / "input" / (seed["id"] + ".txt")
            target.parent.mkdir(exist_ok=True)
            target.write_text(text + "\n")
        entries.append(
            {
                "id": seed["id"],
                "source_format": seed["source_format"],
                "repository": seed["source_repository_group"],
                "file_path": seed["provenance"]["file_path"],
                "family": seed["family"],
                "artifact_scope": seed["artifact_scope"],
                "has_original_request": bool(request),
                "input_text": text,
                "input_path": "input/" + seed["id"] + ".txt" if request else "",
                "code_path": "code/" + seed["id"] + "/" + filename,
                "resource_types": ";".join(
                    sorted({row["type"] for row in parsed["resources"]})
                ),
                "resource_count": len(parsed["resources"]),
                "source_context_flags": len(issues),
                "annotation_status": "NOT_ANNOTATED",
                "training_ready": False,
            }
        )
        audits.append(
            {
                "id": seed["id"],
                "parse": "PASS",
                "source_hash": "PASS",
                "generation_context_issues": issues,
                "request_code_alignment": "PENDING_SEMANTIC_REVIEW",
                "native_validate": "NOT_RUN",
                "training_ready": False,
            }
        )
    with (output / "index.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(entries[0]))
        writer.writeheader()
        writer.writerows(entries)
    (output / "source-audit.json").write_text(
        json.dumps(audits, ensure_ascii=False, indent=2)
    )
    (output / "seeds.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in seeds)
    )
    card = {
        "scope": "source_bank_not_training_labels",
        "records": len(seeds),
        "formats": dict(Counter(row["source_format"] for row in seeds)),
        "graph_shapes": len({row["family"] for row in seeds}),
        "source_repositories": len({row["source_repository_group"] for row in seeds}),
        "original_request_code_pairs": sum(
            bool(row.get("source_request")) for row in seeds
        ),
        "source_context_flagged": sum(
            bool(row["generation_context_issues"]) for row in audits
        ),
        "blueprint_labels": 0,
        "native_checks": "NOT_RUN",
        "semantic_pair_review": "PENDING",
        "training_ready": False,
        "notes": "Original upstream dataset requirements may themselves be synthetic. A graph-shape count is not proof of independent architectures. Code-only sources remain explicit; no blueprint or student target is invented.",
    }
    (output / "dataset-card.json").write_text(
        json.dumps(card, ensure_ascii=False, indent=2)
    )
    (output / "README.md").write_text(
        "# Nguồn IaC chưa annotate\n\nXem index.csv, input/<id>.txt và code/<id>/. "
        "Đây là nguồn để tạo nhãn, chưa phải dataset huấn luyện. Chưa có blueprint. "
        "Yêu cầu gốc từ dataset upstream có thể là dữ liệu tổng hợp. "
        "Mỗi cặp cần review độ khớp yêu cầu/code; flags là phát hiện bảo thủ, không phải kết luận nhãn sai. "
        "Terraform giữ nguyên phạm vi source fragment. Native validation chưa chạy trên bank mở rộng.\n"
    )
    return card


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not Path("/kaggle/working").is_dir():
        raise RuntimeError("Source inventory materialization runs on Kaggle")
    rows = [json.loads(line) for line in args.seeds.read_text().splitlines() if line]
    print(json.dumps(inventory(rows, args.output), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
