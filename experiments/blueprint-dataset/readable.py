"""Export aligned input/blueprint/code files and human-readable CSV indexes."""

import csv
import json


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def write_text_files(root, files):
    root.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        target = (root / name).resolve()
        if not target.is_relative_to(root.resolve()):
            raise ValueError("Dataset file escapes its case directory")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)


def export(records, output):
    output.mkdir(parents=True, exist_ok=False)
    index, summary, materialized = [], [], []
    for position, original in enumerate(records, 1):
        identifier = f"{position:04d}"
        row = {**original, "id": identifier, "original_id": original["id"]}
        blueprint = row["blueprint"]
        input_path, blueprint_path = (
            f"input/{identifier}.json",
            f"blueprint/{identifier}.json",
        )
        write_json(
            output / input_path,
            {"conversation": row["conversation"], "input_files": row["input_files"]},
        )
        write_json(output / blueprint_path, blueprint)
        text = "\n\n".join(
            message["role"].upper() + ":\n" + message["content"]
            for message in row["conversation"]
        )
        if row["input_files"]:
            write_text_files(output / "input" / identifier, row["input_files"])
            text += "\n\nATTACHED FILES: input/" + identifier + "/"
        (output / "input" / (identifier + ".txt")).write_text(text + "\n")
        code_dir, plan_file = "", ""
        if row.get("reference_project"):
            if (
                not blueprint["ready"]
                or row["reference_project"]["validation"]["native_validate"] != "PASS"
            ):
                raise ValueError(
                    "Unresolved/unvalidated reference cannot be exported as code"
                )
            code_dir, plan_file = f"code/{identifier}", f"plan/{identifier}.json"
            write_text_files(output / code_dir, row["reference_project"]["files"])
            write_json(output / plan_file, row["implementation_plan"])
        review_path = f"review/{identifier}.json"
        write_json(
            output / review_path,
            {
                "status": row["status"],
                "note": row["review_note"],
                "independent_human_review": False,
                "training_ready": False,
                "native_proof": row.get("native_proof"),
                "generation_status": "VALIDATED_PREVIEW_REFERENCE"
                if code_dir
                else "BLOCKED_BY_REQUIREMENTS"
                if not blueprint["ready"]
                else "REFERENCE_NOT_AVAILABLE",
            },
        )
        index.append(
            {
                "id": identifier,
                "language": row["language"],
                "format": blueprint["output_format"],
                "scenario": row["scenario"],
                "ready": blueprint["ready"],
                "review_status": row["status"],
                "input_text": text,
                "input_file": input_path,
                "blueprint_file": blueprint_path,
                "plan_file": plan_file,
                "code_dir": code_dir,
                "review_file": review_path,
            }
        )
        summary.append(
            {
                "id": identifier,
                "intent": blueprint["intent"],
                "cloud": blueprint["cloud"],
                "output_format": blueprint["output_format"],
                "region": blueprint["region"],
                "resource_count": len(blueprint["resources"]),
                "resource_types": "; ".join(
                    resource["id"] + ":" + resource["type"]
                    for resource in blueprint["resources"]
                ),
                "ready": blueprint["ready"],
                "blocking_questions": " | ".join(
                    question["question"]
                    for question in blueprint["questions"]
                    if question["blocking"]
                ),
                "conflicts": json.dumps(blueprint["conflicts"], ensure_ascii=False)
                if blueprint["conflicts"]
                else "",
                "proposals": json.dumps(blueprint["proposals"], ensure_ascii=False)
                if blueprint["proposals"]
                else "",
            }
        )
        materialized.append(row)
    for name, rows in (("index.csv", index), ("blueprint_summary.csv", summary)):
        with (output / name).open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(
                stream, fieldnames=list(rows[0]) if rows else ["id"]
            )
            writer.writeheader()
            writer.writerows(rows)
    write_json(output / "metadata/records.json", materialized)
    (output / "README.md").write_text(
        "# MAGI AWS blueprint preview\n\nMở `index.csv` để đọc yêu cầu từng mẫu; mở `blueprint_summary.csv` để xem các trường được tách cột.\n\nCùng một ID liên kết `input/0001.json` → `blueprint/0001.json` → `plan/0001.json` → `code/0001/`. Bản `.txt` giúp đọc hội thoại; folder `input/<id>/` chứa code đính kèm nếu có.\n\nMẫu thiếu thông tin, mâu thuẫn hoặc chưa chấp nhận đề xuất sẽ không có code đầu ra. `review/<id>.json` ghi tình trạng kiểm tra.\n\nĐây là bộ preview để đánh giá thử, chưa phải dataset huấn luyện hoàn chỉnh. Metadata máy đọc nằm riêng trong `metadata/`; công cụ tạo dữ liệu không nằm trong dataset này.\n"
    )
    return materialized
