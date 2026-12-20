"""Publish a hash-bound partial final review without modifying its sealed files."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def sha(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def prepare(source, metadata, output):
    source = source.resolve(strict=True)
    folder = source.name
    if not folder.startswith("paired-"):
        raise ValueError("Unexpected review folder")
    manifest_path = "metadata/content-manifest.json"
    manifest_bytes = (source / manifest_path).read_bytes()
    manifest = json.loads(manifest_bytes)
    data = {manifest_path: manifest_bytes}
    for name, expected in manifest.items():
        path = source / name
        if path.is_symlink() or not path.resolve().is_relative_to(source):
            raise ValueError("Unsafe packet path: " + name)
        content = path.read_bytes()
        if sha(content) != expected:
            raise ValueError("Packet hash mismatch: " + name)
        data[name] = content
    if set(data) != {
        str(p.relative_to(source)) for p in source.rglob("*") if p.is_file()
    }:
        raise ValueError("Unexpected packet file")
    final = json.loads(data["metadata/final-double-check.json"])
    audit = json.loads(data["metadata/dataset-audit.json"])
    if final["status"] != "PASS" or final["reviewed"] != final["expected_records"]:
        raise ValueError("Final review of available scope is incomplete")
    for field, name in [
        ("case_review_sha256", "case-review.jsonl"),
        ("task_verdicts_sha256", "task-verdicts.jsonl"),
        ("construction_recheck_sha256", "construction-recheck-manifest.json"),
    ]:
        if final[field] != sha(data["metadata/" + name]):
            raise ValueError("Final review evidence changed: " + name)
    # Preserve every sealed byte in the archive. Only top-level CSV copies get
    # a Kaggle-root prefix; original CSVs remain relative to their own folder.
    top = {}
    csv_paths = {
        "index.csv": ("input", "blueprint", "code", "plan", "review", "source_file"),
        "blueprint_summary.csv": ("blueprint",),
        "source-references.csv": ("raw_reference",),
        "review-status.csv": ("review",),
    }
    counts = {}
    for name, fields in csv_paths.items():
        records = list(csv.DictReader(io.StringIO(data[name].decode("utf-8-sig"))))
        for row in records:
            for field in fields:
                value = row.get(field)
                if not value:
                    continue
                relative = value.rstrip("/")
                path = source / relative
                if not path.resolve().is_relative_to(source) or not path.exists():
                    raise ValueError("CSV path does not resolve: " + value)
                row[field] = folder + "/" + value
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
        top[name] = stream.getvalue().encode("utf-8-sig")
        counts[name] = len(records)
    for name in ("coverage-matrix.csv", "coverage.csv"):
        top[name] = data[name]
    for name in ("dataset-audit.json", "dataset-audit.md", "final-double-check.json"):
        top[name] = data["metadata/" + name]
    top["README.md"] = f"""# AWS blueprint dataset — reviewed partial corpus

Open **index.csv** for input → blueprint → code/plan/review by ID.
All paths in the top-level CSV copies are relative to the Kaggle dataset root.
The archive **{folder}.zip** expands to **{folder}/**. Its original files are
unchanged; CSVs inside that folder use paths relative to that folder.

The fresh independent review covered {final["reviewed"]} candidates and passed
the available semantic scope. There are {audit["target_code_rows"]} code targets,
{audit["ready_without_code"]} ready intake rows with writer targets still withheld,
and {audit["blocked"]} blocked conversations. See the full task counts and pending
gates in dataset-audit.json. **Fully accepted: {audit["accepted"]}.**

`training_ready={str(audit["training_ready"]).lower()}` and
`formal_benchmark_allowed={str(audit["formal_benchmark_allowed"]).lower()}`.
Global source, coverage, target and grouped-split work remains. No model has
been selected and no LoRA has been trained. Reviews are agent-authored, not
human gold. Native proofs are static; no AWS deployment was performed.

Read {folder}/README.md for detailed scope and historical status fields.
Top-level CSV path changes are publication copies, not changes to reviewed
student inputs, blueprints, code, plans, views or review decisions.
""".encode()
    output.mkdir(parents=True, exist_ok=False)
    archive = output / (folder + ".zip")
    with ZipFile(archive, "x", ZIP_DEFLATED) as z:
        for name, content in sorted(data.items()):
            z.writestr(name, content)
    with ZipFile(archive) as z:
        if z.testzip() or set(z.namelist()) != set(data):
            raise ValueError("ZIP round trip failed")
        for name, content in data.items():
            if z.read(name) != content:
                raise ValueError("ZIP bytes differ: " + name)
    for name, content in top.items():
        (output / name).write_bytes(content)
    (output / "dataset-metadata.json").write_bytes(metadata.read_bytes())
    publication = {
        "files": {
            p.name: sha(p.read_bytes())
            for p in output.iterdir()
            if p.name != "dataset-metadata.json"
        },
        "source_packet_content_manifest_sha256": sha(manifest_bytes),
        "source_commit": audit["source_commit"],
        "publication_tool_sha256": sha(Path(__file__).read_bytes()),
        "sealed_files_preserved": len(data),
        "top_csv_rows": counts,
        "final_review_available_scope": final["status"],
        "training_ready": audit["training_ready"],
        "formal_benchmark_allowed": audit["formal_benchmark_allowed"],
        "archive_entries": "flat; Kaggle supplies the archive filename stem",
    }
    (output / "publication-manifest.json").write_bytes(json_bytes(publication))
    print(json.dumps(publication, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-packet", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.source_packet, args.metadata, args.output)


if __name__ == "__main__":
    main()
