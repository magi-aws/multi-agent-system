"""Independently recheck serialized CFN adoption targets and historical evidence."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "paired"))
import cfn_adoption
from d01_review import SEMANTIC
from expansion import adapter, bp, views
from g02_batch import proof_context, validate_response
from g02_export import verify_packet


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    return sha(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode())


def audit(root):
    def read(name):
        return json.loads((root / name).read_bytes())

    def rows(name):
        return [json.loads(line) for line in (root / name).read_bytes().splitlines()]

    manifest = read("metadata/content-manifest.json")
    for name, expected in manifest.items():
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()) or sha(path.read_bytes()) != expected:
            raise ValueError("Packet path/hash mismatch: " + name)
    if set(manifest) | {"metadata/content-manifest.json"} != {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}:
        raise ValueError("Unsealed packet file")
    records = rows("metadata/records.jsonl")
    verify_packet(root, records)  # Replays repairs and checks all tables/views.
    first = {r["record_id"]: r for r in rows("history/g02_first/adopt.jsonl")}
    for entry in rows("history/g02_first/adopt.semantic.jsonl"):
        decision = first[entry["id"]]
        if entry["reviewer"] != decision["reviewer"] or entry["record_sha256"] != decision["record_sha256"]:
            raise ValueError("Initial semantic decision binding mismatch")
        decision["semantic"] = entry["semantic"]
    semantic = {r["id"]: r for r in rows("metadata/final-semantic.jsonl")}
    final = {r["record_id"]: r for r in rows("metadata/case-review.jsonl")}
    old = {r["id"]: r for r in rows("history/g02_first/records.jsonl")}
    profile = read("native/profile.json")
    source = Path(__file__).resolve().parent / "paired"
    for key, filename in (("runner_sha256", "cfn_adoption.py"), ("script_sha256", "g02_batch.py"), ("environment_sha256", "native_safe.py")):
        if profile[key] != sha((source / filename).read_bytes()):
            raise ValueError("Historical runner source pin mismatch: " + filename)
    if profile["wheel_sha256"] != cfn_adoption.WHEEL_SHA or profile["package_sha256"] != digest(read("native/package-files.json")):
        raise ValueError("Native package evidence mismatch")
    for stage in ("g02_first", "g02_final"):
        for name, expected in read("history/" + stage + "/manifest.json").items():
            if sha((root / "history" / stage / name).read_bytes()) != expected:
                raise ValueError("Review snapshot changed")
    statuses, projects, examined = Counter(), set(), []
    for record in records:
        identifier, sid = record["id"], record["source"]
        before, review = old[identifier], final[identifier]
        seed = read("provenance/" + sid + "/seed.json")
        bp.validate_blueprint(record["gold"], record["student"]["conversation"], record["student"]["files"])
        validate_response(record)
        if record["catalog"] != adapter(record["gold"]) or record["views"] != views(record):
            raise ValueError("Catalog/student task leakage or serialization mismatch")
        if record["student"] != before["student"] or record["files"] != before["files"] or record["files"] != seed["files"]:
            raise ValueError("Adopted source or visible input changed")
        if digest(seed) != record["source_sha256"] or review["input_sha256"] != digest(record["student"]) or review["blueprint_sha256"] != digest(record["gold"]):
            raise ValueError("Source/input/blueprint binding mismatch")
        if review["initial_decision_sha256"] != digest(first[identifier]) or review["reviewer"] == first[identifier]["reviewer"] or review["review_context"] == first[identifier]["review_context"]:
            raise ValueError("Final reviewer separation missing")
        entry = semantic[identifier]
        if entry["record_sha256"] != digest(record) or entry["reviewer"] != review["reviewer"] or set(entry["semantic"]) != set(SEMANTIC):
            raise ValueError("Final semantic decision binding mismatch")
        if any(status != "PASS" or not reason for status, reason in entry["semantic"].values()):
            raise ValueError("Unresolved adoption semantic check")
        if review["accepted"] or review["training_ready"] or review["human_review"]:
            raise ValueError("Unexpected approval flag")
        for task, outcome in review["task_availability"].items():
            if outcome["status"] != "PASS" or outcome["sha256"] != digest(record["views"][task]) or not outcome["reason"]:
                raise ValueError("Task decision changed")
            statuses[task] += 1
        if sid in projects:
            continue
        pair = [r for r in records if r["source"] == sid]
        proof = read(record["native_proof"])
        filename = next(iter(record["files"]))
        expected_command = ["/home/ubuntu/magi-dataset-tools/python-v1/bin/python", *cfn_adoption.lint_command()[1:], "--format", "json", filename]
        if proof["command"] != expected_command or proof["context"] != proof_context(pair, profile) or proof["context_sha256"] != digest(proof["context"]):
            raise ValueError("Historical native command/context mismatch")
        if proof["exit"] != 0 or proof["status"] != "PASS" or json.loads(proof["stdout"]):
            raise ValueError("Native check did not pass")
        for key in ("stdout", "stderr"):
            if proof[key + "_sha256"] != sha(proof[key].encode()):
                raise ValueError("Native raw log changed")
        for row in pair:
            if row["native_proof_sha256"] != sha((root / row["native_proof"]).read_bytes()):
                raise ValueError("Native record proof hash changed")
        projects.add(sid)
        context = record["gold"]["constraints"]["template_context"]
        examined.append(dict(source=sid, file=filename, resources=len(record["gold"]["resources"]),
            parameters=list(context.get("Parameters", {})), context_keys=list(context)))
    if len(records) != 28 or len(projects) != 14 or dict(statuses) != {t: 28 for t in statuses}:
        raise ValueError("Unexpected adoption scope")
    return dict(records=28, native_projects=14, task_views=dict(statuses), sealed_files=len(manifest) + 1,
        source_inputs_code_full_template_context_catalog_views_repairs_review_separation_and_proof_bindings_verified=True,
        examined_templates=examined, historical_checks_reexecuted=False, training_ready=False, formal_benchmark_allowed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.packet)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
