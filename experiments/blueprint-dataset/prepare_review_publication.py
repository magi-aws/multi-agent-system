"""Package a verified VM review packet with portable Kaggle CSV paths.

Kaggle expands an uploaded ZIP under its filename stem. The archive named
paired-review.zip must therefore contain flat packet files, not a second
paired-review directory. Label/code payloads are copied byte-for-byte.
"""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def prepare(source, metadata, output, local_audit=None):
    source = source.resolve(strict=True)
    original = json.loads((source / "content-manifest.json").read_bytes())
    data = {}
    for name, expected in original.items():
        path = source / name
        if not path.resolve().is_relative_to(source) or path.is_symlink():
            raise ValueError("Unsafe packet path: " + name)
        content = path.read_bytes()
        if sha(content) != expected:
            raise ValueError("Packet hash mismatch: " + name)
        data[name] = content
    if set(data) | {"content-manifest.json"} != {
        str(p.relative_to(source)) for p in source.rglob("*") if p.is_file()
    }:
        raise ValueError("Unexpected packet files")
    before = sha(data["blueprint_summary.csv"])
    summary = list(
        csv.DictReader(io.StringIO(data["blueprint_summary.csv"].decode("utf-8-sig")))
    )
    for row in summary:
        row["blueprint"] = "paired-review/dataset/" + row["blueprint"]
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(summary[0]))
    writer.writeheader()
    writer.writerows(summary)
    data["blueprint_summary.csv"] = stream.getvalue().encode("utf-8-sig")
    index = list(csv.DictReader(io.StringIO(data["index.csv"].decode("utf-8-sig"))))
    for records, fields in [
        (index, ("input", "blueprint", "code", "plan", "historical_review")),
        (summary, ("blueprint",)),
    ]:
        for row in records:
            for field in fields:
                name = row[field]
                if name:
                    if not name.startswith("paired-review/"):
                        raise ValueError("Unexpected CSV root: " + name)
                    relative = name.removeprefix("paired-review/").rstrip("/")
                    if relative not in data and not any(
                        p.startswith(relative + "/") for p in data
                    ):
                        raise ValueError("CSV path has no packet file: " + name)
    transform = {
        "source_packet_manifest_sha256": sha(
            (source / "content-manifest.json").read_bytes()
        ),
        "publication_tool_sha256": sha(Path(__file__).read_bytes()),
        "archive": "paired-review.zip",
        "zip_entries": "flat; Kaggle supplies paired-review/",
        "changes": [
            {
                "path": "blueprint_summary.csv",
                "before": before,
                "after": sha(data["blueprint_summary.csv"]),
                "reason": "Make human-facing summary paths relative to the Kaggle dataset root.",
            }
        ],
        "student_inputs_blueprints_code_plans_and_task_views_changed": False,
        "training_ready": False,
        "final_double_check": "PENDING",
    }
    data["publication-transform.json"] = encoded(transform)
    manifest = {name: sha(content) for name, content in sorted(data.items())}
    data["content-manifest.json"] = encoded(manifest)
    output.mkdir(parents=True, exist_ok=False)
    archive = output / "paired-review.zip"
    with ZipFile(archive, "x", ZIP_DEFLATED) as z:
        for name, content in sorted(data.items()):
            z.writestr(name, content)
    with ZipFile(archive) as z:
        if z.testzip() or set(z.namelist()) != set(data):
            raise ValueError("ZIP round trip failed")
        for name, content in data.items():
            if z.read(name) != content:
                raise ValueError("ZIP bytes differ: " + name)
    for name in (
        "index.csv",
        "blueprint_summary.csv",
        "review-status.csv",
        "packet-report.json",
        "README.md",
        "publication-transform.json",
    ):
        (output / name).write_bytes(data[name])
    if local_audit:
        (output / "local-audit.json").write_bytes(local_audit.read_bytes())
    (output / "dataset-metadata.json").write_bytes(metadata.read_bytes())
    top = {
        p.name: sha(p.read_bytes())
        for p in output.iterdir()
        if p.name != "dataset-metadata.json"
    }
    report = {
        "files": top,
        "packet_files": len(data),
        "records": len(index),
        "archive_sha256": sha(archive.read_bytes()),
        "csv_paths_checked": True,
        "training_ready": False,
        "final_double_check": "PENDING",
    }
    (output / "publication-manifest.json").write_bytes(encoded(report))
    print(json.dumps({"output": str(output), **report}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-packet", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--local-audit", type=Path)
    args = parser.parse_args()
    prepare(args.source_packet, args.metadata, args.output, args.local_audit)


if __name__ == "__main__":
    main()
