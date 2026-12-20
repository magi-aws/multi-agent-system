"""Attach an explicitly pending E01 supplement to the immutable F01 publication."""

import argparse
import csv
import hashlib
import json
import re
import shutil
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded(value) + b"\n")


def csv_write(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def verified_manifest(root):
    data = (root / "content-manifest.json").read_bytes()
    manifest = json.loads(data)
    for name, digest in manifest.items():
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root) or sha(path.read_bytes()) != digest:
            raise ValueError("Sealed path/hash mismatch: " + name)
    return manifest, sha(data)


def run(args):
    manifest, construction_pin = verified_manifest(args.e01.resolve(strict=True))
    rows = [json.loads(line) for line in (args.e01 / "records.jsonl").read_bytes().splitlines()]
    if len(rows) != 16 or len({row["id"] for row in rows}) != 16:
        raise ValueError("This supplement expects the sealed 16-row E01 batch")
    seeds = {row["id"]: row for row in map(json.loads, args.seeds.read_bytes().splitlines())}
    verified_manifest(args.rights.resolve(strict=True))
    with (args.progress / "source-provenance.csv").open(encoding="utf-8-sig") as handle:
        sources = {row["source"]: row for row in csv.DictReader(handle)}
    args.output.mkdir(parents=True, exist_ok=False)
    # Retain all F01 bytes and its 116-case primary tables. New material has
    # separate, visibly pending filenames and does not replace final verdicts.
    for source in args.previous.iterdir():
        if not source.is_file() or source.is_symlink():
            raise ValueError("Expected flat prior upload folder")
        shutil.copyfile(source, args.output / source.name)
    packet = args.output / "pending-writer-e01"
    packet.mkdir()
    for name in manifest:
        target = packet / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(args.e01 / name, target)
    save(packet / "metadata" / "construction-manifest.json", manifest)
    save(packet / "metadata" / "publication-context.json", {
        "construction_manifest_sha256": construction_pin,
        "script_sha256": sha(Path(__file__).read_bytes()), "training_ready": False,
        "formal_benchmark_allowed": False, "semantic_review": "PENDING"})
    index = []
    for row in rows:
        identifier, sid = row["id"], row["source"]
        if any(not re.fullmatch(r"[a-z0-9-]+", value) for value in [identifier, sid]):
            raise ValueError("Invalid candidate/source ID")
        if not row["gold"]["ready"] or row["review_status"] != "PENDING" or row["training_ready"]:
            raise ValueError("Unexpected candidate approval/readiness")
        for name, value in row["files"].items():
            if (packet / "code" / sid / name).read_bytes() != value.encode():
                raise ValueError("Candidate code differs from sealed bytes")
        proof_bytes = (packet / row["native_proof"]).read_bytes()
        proof = json.loads(proof_bytes)
        if sha(proof_bytes) != row["native_proof_sha256"] or proof["status"] != "PASS":
            raise ValueError("Native proof mismatch")
        if sha(encoded(proof["context"])) != proof["context_sha256"]:
            raise ValueError("Native context mismatch")
        if proof["context"]["plan_sha256"] != sha(encoded(row["plan"])):
            raise ValueError("Plan binding mismatch")
        if proof["context"]["source_sha256"] != sha(encoded(seeds[sid])):
            raise ValueError("Original source binding mismatch")
        for name, value in row["files"].items():
            if proof["context"]["project_sha256"][name] != sha(value.encode()):
                raise ValueError("Native project binding mismatch")
        seed_path = packet / "teacher-reference" / sid / "seed.json"
        save(seed_path, seeds[sid])
        for evidence in (args.rights / sid).iterdir():
            if evidence.is_file() and not evidence.is_symlink():
                destination = packet / "source-rights" / sid / evidence.name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(evidence, destination)
        for name, value in seeds[sid]["files"].items():
            target = seed_path.parent / "code" / name
            if not target.resolve().is_relative_to(seed_path.parent.resolve()):
                raise ValueError("Invalid reference file path")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(value.encode())
        target = {"status": "ready", "files": row["files"]}
        views = {
            "requirements_to_blueprint": {"input": row["student"], "target": row["gold"]},
            "requirements_to_code": {"input": row["student"], "target": target},
            "blueprint_to_code": {"input": {"blueprint": row["gold"], "files": row["student"]["files"]}, "target": target},
        }
        for task, view in views.items():
            save(packet / "candidate-views" / task / (identifier + ".json"), {
                "id": identifier, **view, "semantic_review": "PENDING", "training_ready": False})
        save(packet / "review" / (identifier + ".json"), {
            "id": identifier, "status": "PENDING", "training_ready": False,
            "tasks": {task: "PENDING" for task in views},
            "required": "Independent semantic review, repairs and a fresh context double-check of retained final views.",
            "source_evidence": sources[sid]["status"],
            "native_scope": "Static configuration only; no AWS plan/apply/deploy or live dependency verification."})
        index.append({"id": identifier, "source": sid, "language": row["language"],
            "input": "input/" + identifier + ".json", "blueprint": "blueprint/" + identifier + ".json",
            "plan": "plan/" + identifier + ".json", "code": "code/" + sid + "/main.tf",
            "review": "review/" + identifier + ".json", "native_proof": row["native_proof"],
            "teacher_reference": "teacher-reference/" + sid + "/seed.json",
            "native": "PASS_STATIC_ONLY", "semantic_review": "PENDING",
            "source_evidence": sources[sid]["status"], "training_ready": False,
            "input_text": "\n".join(turn["role"] + ": " + turn["content"] for turn in row["student"]["conversation"])})
    csv_write(packet / "index.csv", index)
    (packet / "README.md").write_text(
        "# E01 candidate writer supplement\n\n"
        "16 existing D01 IDs now have 8 shared EN/VI code projects. These are additional targets, not 16 new unique examples. "
        "All 8 projects passed pinned Terraform fmt, backend-disabled init and validate. All semantic reviews remain PENDING. "
        "No rows are approved for training or formal model selection.\n\n"
        "Open index.csv to follow input → blueprint → plan → code by ID. Candidate views cover the three main tasks; "
        "blueprint_to_code uses the gold blueprint. They are review material, not approved training exports.\n\n"
        "teacher-reference is privileged construction/review context. It must never be inserted into student attachments "
        "unless the actual user supplied that file. Original source grants and unresolved provenance are tracked separately.\n\n"
        "Instruction/code provenance includes SASVAAI/terraform-multicloud and its dataset attribution. "
        "Its declared dataset license is CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). "
        "Per-source pinned URLs, project license and NOTICE evidence are retained under source-rights and teacher-reference; "
        "a pending source remains pending even when a current upstream grant exists.\n\n"
        "Native validation does not check live AMI/subnet/role availability or deployability. Fresh semantic review after repairs is required.\n")
    extended = {str(path.relative_to(packet)): sha(path.read_bytes()) for path in packet.rglob("*") if path.is_file()}
    save(packet / "content-manifest.json", extended)
    csv_paths = ["input", "blueprint", "plan", "code", "review", "native_proof", "teacher_reference"]
    top_index = [{key: "pending-writer-e01/" + value if key in csv_paths else value for key, value in row.items()} for row in index]
    csv_write(args.output / "pending-writer-index.csv", top_index)
    with (args.progress / "case-status.csv").open(encoding="utf-8-sig") as handle:
        case_status = list(csv.DictReader(handle))
    added_ids = {row["id"] for row in rows}
    if not added_ids.issubset({row["id"] for row in case_status}):
        raise ValueError("Supplement IDs are absent from the construction index")
    for case in case_status:
        case.setdefault("writer_candidate_stage", "D01" if case["new_writer_proposal"] == "True" else "")
        if case["id"] in added_ids:
            case.update(new_writer_proposal="True", sealed_writer_has_code="True",
                writer_semantic_review="PENDING", writer_candidate_stage="E01")
    csv_write(args.output / "checkpoint-case-status.csv", case_status)
    shutil.copyfile(args.progress / "source-provenance.csv", args.output / "source-provenance-status.csv")
    save(args.output / "pending-writer-status.json", {
        "candidate_ids_in_construction": 204, "f01_available_scope_reviewed_ids": 116,
        "new_intake_pending_ids": 88, "d01_previous_writer_candidates_pending": 28,
        "e01_new_code_target_ids": 16, "e01_native_pass_projects": 8,
        "all_writer_proposals_pending": sum(case["new_writer_proposal"] == "True" for case in case_status),
        "sealed_writer_code_targets_pending": sum(case["sealed_writer_has_code"] == "True" for case in case_status),
        "source_code_and_grant_evidence": 71, "source_evidence_pending": 7,
        "training_ready": False, "formal_benchmark_allowed": False,
        "note": "The primary index and F01 review tables retain 116 reviewed available-scope cases. The E01 supplement is pending."})
    with ZipFile(args.output / "pending-writer-e01.zip", "x", ZIP_DEFLATED) as archive:
        for path in sorted(packet.rglob("*")):
            if path.is_file():
                archive.write(path, str(path.relative_to(packet)))
    shutil.rmtree(packet)
    with (args.output / "README.md").open("a") as handle:
        handle.write("\n\n## Pending E01 supplement\n\n"
            "pending-writer-index.csv links 16 existing D01 IDs to new code targets, input, blueprint, plan and native proof. "
            "These targets passed static Terraform validation and await independent semantic review. "
            "checkpoint-case-status.csv lists all 204 construction IDs; source-provenance-status.csv tracks 71 matched source/grant "
            "evidence records and seven pending sources. The original F01 files and its 116-case tables remain unchanged. "
            "Nothing is approved for training or formal benchmarking.\n")
    previous_manifest = (args.previous / "publication-manifest.json").read_bytes()
    current_files = {path.name: sha(path.read_bytes()) for path in args.output.iterdir()
        if path.is_file() and path.name not in {"publication-manifest.json", "dataset-metadata.json"}}
    table_counts = {}
    for path in args.output.glob("*.csv"):
        with path.open(encoding="utf-8-sig") as handle:
            table_counts[path.name] = len(list(csv.DictReader(handle)))
    save(args.output / "publication-manifest.json", {
        "version": "magi.pending-supplement.publication.1", "files": current_files,
        "previous_publication_manifest_sha256": sha(previous_manifest),
        "publication_tool_sha256": sha(Path(__file__).read_bytes()),
        "f01_archive_sha256": sha((args.output / "paired-final-f01.zip").read_bytes()),
        "e01_construction_manifest_sha256": construction_pin,
        "e01_sealed_files_preserved": len(manifest), "e01_published_manifest_files": len(extended),
        "top_csv_rows": table_counts, "f01_final_review_available_scope": "PASS",
        "e01_semantic_review": "PENDING", "training_ready": False,
        "formal_benchmark_allowed": False, "archive_entries": "flat; Kaggle supplies each archive filename stem"})
    print(json.dumps({"e01_original_files_unchanged": len(manifest), "pending_packet_files": len(extended),
        "pending_rows": len(index), "formal_benchmark_allowed": False, "training_ready": False}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ["e01", "seeds", "rights", "progress", "previous", "output"]:
        parser.add_argument("--" + name, type=Path, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
