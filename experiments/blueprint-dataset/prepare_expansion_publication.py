"""Publish immutable D01/D02 review packets with a combined, navigable index."""

import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
from zipfile import ZipFile


PACKETS = {
    "paired-d01": ("9eb078581a69fb96cb75bc6467cb730e9e6cb0559c519742587b8b0646a4be46",
        "383a4b89dc75fc6198239f149e060f34ccb204c2cdb841f4fa69a2ca0523fc6f", 2443),
    "paired-d02": ("673414180bd43e69250ae162139c9ce582e29ba76dfc08170221db84acfdee21",
        "5826a17f33f3a5ecace44f1dc9cb912dcd50dae978eb8b24bd32f9fd2a91d37b", 454),
    "g02-triage": ("bcc1b700c05e122f98657b418e59bc19982b82a6ba1bf01c29995c894d472524",
        "38974bea944c82e3d3610f3845e100d4dca98020dbc4c28be1e0b233ce1ace8a", 10),
}
PATH_FIELDS = {"input", "blueprint", "code", "plan", "review", "native", "catalog", "source_file", "rights"}
TASKS = ("requirements_to_blueprint", "requirements_to_code", "blueprint_to_code")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def json_bytes(value):
    return encoded(value) + b"\n"


def safe_name(name):
    path = PurePosixPath(name)
    if not name or path.is_absolute() or any(p in (".", "..") for p in name.split("/")) or "\\" in name:
        raise ValueError("Unsafe packet path: " + name)
    return name


def load_packet(path, expected_sha, manifest_sha, count):
    if path.is_symlink() or sha(path.read_bytes()) != expected_sha:
        raise ValueError("Archive hash mismatch: " + str(path))
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or len(names) != count or archive.testzip():
            raise ValueError("Archive inventory/CRC mismatch")
        data = {}
        for info in archive.infolist():
            safe_name(info.filename)
            if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError("Expected regular packet files")
            data[info.filename] = archive.read(info)
    manifest_name = "metadata/content-manifest.json"
    if sha(data[manifest_name]) != manifest_sha:
        raise ValueError("Content manifest mismatch")
    manifest = json.loads(data[manifest_name])
    if set(data) != set(manifest) | {manifest_name}:
        raise ValueError("Unsealed archive content")
    for name, digest in manifest.items():
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or sha(data[name]) != digest:
            raise ValueError("Sealed file mismatch: " + name)
    return data


def csv_read(content):
    return list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))


def csv_bytes(rows):
    if not rows:
        raise ValueError("Expected nonempty publication table")
    fields = list(dict.fromkeys(key for row in rows for key in row))
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def prefix_paths(rows, data, prefix, fields=PATH_FIELDS):
    result = []
    for original in rows:
        row = original.copy()
        for field in fields:
            value = row.get(field, "")
            if not value:
                continue
            safe_name(value.rstrip("/"))
            present = any(n.startswith(value) for n in data) if value.endswith("/") else value in data
            if not present:
                raise ValueError("Unresolved CSV path: " + field + "=" + value)
            row[field] = prefix + "/" + value
        result.append(row)
    return result


def final_check(data, kind):
    audit = json.loads(data["metadata/dataset-audit.json"])
    final = json.loads(data["metadata/final-double-check.json"])
    records = [json.loads(line) for line in data["metadata/records.jsonl"].splitlines()]
    cases = [json.loads(line) for line in data["metadata/case-review.jsonl"].splitlines()]
    current = {row["id"]: row for row in records}
    reviews = {row["record_id"]: row for row in cases}
    if len(current) != len(records) or len(reviews) != len(cases) or set(current) != set(reviews):
        raise ValueError("Final record/review inventory mismatch")
    if kind == "paired-d01":
        if not final["complete"] or final["pending_ids"] or set(final["outcomes"]) != set(current):
            raise ValueError("D01 final review incomplete")
        for identifier, outcome in final["outcomes"].items():
            if outcome["record_sha256"] != sha(encoded(current[identifier])) or outcome["verdict"] != "PASS":
                raise ValueError("D01 final record mismatch")
    else:
        if set(final["rows"]) != set(current):
            raise ValueError("D02 final review incomplete")
        for identifier, digest in final["rows"].items():
            if digest != sha(encoded(reviews[identifier])):
                raise ValueError("D02 final review mismatch")
    for identifier, review in reviews.items():
        if review["record_sha256"] != sha(encoded(current[identifier])) or review["verdict"] != "PASS":
            raise ValueError("Final case hash/verdict mismatch")
        if review["accepted"] or review["training_ready"]:
            raise ValueError("Unexpected release approval")
    if audit["training_ready"] or audit.get("formal_benchmark_allowed", audit.get("benchmark_allowed")):
        raise ValueError("Unexpected formal release flag")
    return audit


def prepare(args):
    payloads = {name: load_packet(args.source / (name + ".zip"), *pins) for name, pins in PACKETS.items()}
    audits = {name: final_check(payloads[name], name) for name in ("paired-d01", "paired-d02")}
    dispositions = {row["source"]: row for row in csv_read(payloads["g02-triage"]["source-dispositions.csv"])}
    top, index, summaries, gates = {}, [], [], []
    for name in ("paired-d01", "paired-d02"):
        data = payloads[name]
        rows = csv_read(data["index.csv"])
        if name == "paired-d02":
            for row in rows:
                row.update(batch="D02", entry_point="conversation", eligible="False", training_ready="False",
                    source_file="provenance/" + row["source"] + "/seed.json",
                    rights="provenance/" + row["source"] + "/rights.json")
        rows = prefix_paths(rows, data, name)
        for row in rows:
            if row["accepted"] != "False" or row["training_ready"] != "False" or row["split"] != "pending":
                raise ValueError("Unexpected case release status")
            row.update(source_disposition=dispositions[row["source"]]["disposition"], packet=name)
        index.extend(rows)
        summaries.extend(prefix_paths(csv_read(data["blueprint_summary.csv"]), data, name, {"blueprint"}))
        gates.extend(dict(packet=name, **row) for row in csv_read(data["gates.csv"]))
        for suffix in ("dataset-audit.json", "final-double-check.json"):
            top[name + "-" + suffix] = data["metadata/" + suffix]
    if len(index) != 232 or len({row["id"] for row in index}) != 232:
        raise ValueError("Combined case inventory differs from reviewed release")
    if Counter(row["ready"] for row in index) != {"True": 144, "False": 88}:
        raise ValueError("Combined readiness differs from reviewed release")
    for name, rows in [("index.csv", index), ("blueprint_summary.csv", summaries), ("gates.csv", gates)]:
        top[name] = csv_bytes(rows)
    top["review-status.csv"] = csv_bytes([{key: row.get(key, "") for key in
        ("id", "packet", "ready", "review_status", *TASKS, "source_disposition", "eligible", "accepted", "training_ready", "review")} for row in index])
    top["source-rights.csv"] = csv_bytes(prefix_paths(csv_read(payloads["paired-d01"]["source-rights.csv"]),
        payloads["paired-d01"], "paired-d01", {"rights"}))
    for name in ("source-dispositions.csv", "external-pairs.csv", "parse-failures.csv"):
        top[name] = payloads["g02-triage"][name]
    top["coverage.csv"] = csv_bytes([dict(packet=packet, **dict(zip(
        ("format", "language", "scenario", "ready", "code"), key)), count=count)
        for packet in ("paired-d01", "paired-d02")
        for key, count in sorted(Counter((r["format"], r["language"], r["scenario"], r["ready"], str(bool(r["code"])))
            for r in index if r["packet"] == packet).items())])
    counts = {task: dict(Counter(row[task] for row in index)) for task in TASKS}
    if counts != {"requirements_to_blueprint": {"PASS": 232},
            "requirements_to_code": {"PASS": 206, "NOT_APPLICABLE": 26},
            "blueprint_to_code": {"PASS": 206, "NOT_APPLICABLE": 26}}:
        raise ValueError("Combined task decisions differ from reviewed release")
    report = dict(version="magi.expansion.publication.1", unique_candidates=len(index), ready_code_targets=144,
        blocked=62, inspect=26, source_count=len(dispositions), applicable_task_views=644, task_statuses=counts,
        source_dispositions=dict(Counter(row["disposition"] for row in dispositions.values())),
        matched_grant_evidence=71, unresolved_source_grants=7, audited_independent_groups=0,
        accepted=0, training_ready=False, formal_benchmark_allowed=False, frozen=False,
        reviews="Agent-authored available semantic scope; no human gold approval.",
        source_packet_audits=audits, source_snapshots_unchanged=True,
        publication_checks="Publication manifest binds this upload; controller stores actual download verification separately.")
    top["dataset-audit.json"] = json_bytes(report)
    top["README.md"] = b"""# AWS IaC paired dataset: reviewed partial corpus

Start with **index.csv**: one row per ID, with readable input_text and paths to
input -> blueprint -> plan -> code, catalog, native evidence and review.
**blueprint_summary.csv** shows resource types, readiness and question counts.
**review-status.csv** shows each of the three task decisions.

There are 232 unique candidate IDs: 144 ready with code, 62 blocked conversations
and 26 inspections. The D01 packet has 204 IDs (including preserved F01 history);
the separate D02 packet adds 28 bilingual baseline-adoption cases from the same
14 CloudFormation templates, adding ZERO independent groups. All 644 applicable
task views passed agent semantic review; 52 inspection writer views are N/A.
The D01 delta and D02 records include independent review, repairs and fresh final
checks. Reviews are agent-authored and static native checks do not prove AWS
deployment or live dependency availability.

**Fully accepted: 0. training_ready=false. formal_benchmark_allowed=false.**
No frozen split, selected model or LoRA weights. These are inspection candidates,
not an approved training export. 71/78 sources have matched code and pinned grant
evidence; seven remain unresolved. Source rights, semantic benchmark overlap,
independent grouping, coverage and freeze still need work. Operational targets
remain 1,000 accepted examples, 50 audited independent groups and eight categories.

**source-dispositions.csv** supplements the earlier packet snapshots: five CFN
template lineages are excluded (three normalized matches and two related
templates), and two TF lineages are quarantined. Every descendant inherits its
source hold. The primary index exposes the current source_disposition. Such rows
remain visible for audit but must not be used for training or formal evaluation.
Other unresolved leads, 12 benchmark parse failures and IaCGen coverage remain
pending. Absence of a matched duplicate does not establish independence.

Top-level CSV paths are relative to the Kaggle dataset root. Kaggle expands
paired-d01.zip, paired-d02.zip and g02-triage.zip into same-named folders. Every
sealed file and original ZIP is preserved byte for byte. Historical flags and
publication-pending gates describe their original stages; the current upload is
bound by publication-manifest.json, with download verification kept by controller.
Use the top-level index for the current 232-case view; metadata/records.jsonl in
D01 is its 116-case delta, with the other 88 current IDs referenced in history/F01.
The archived F01 snapshot also retains 28 superseded IDs for audit, not extra rows.

Original requests/code, dataset attribution, upstream revisions, retained grant
and NOTICE evidence are under paired-d01/provenance. SASVAAI/terraform-multicloud
declares CC BY 4.0: https://creativecommons.org/licenses/by/4.0/ . Per-project
grants and unresolved source states are separate. Privileged teacher references
must not enter student input unless the actual conversation attaches that code.
CFN adoption cases explicitly attach and adopt their entire original template;
their copy targets should be reported separately when assessing generation.

Future model comparison must evaluate requirement -> code, requirement ->
blueprint and GOLD blueprint -> code with equal task weights. The separate
pipeline diagnostic must consume the ACTUAL predicted blueprint, with no gold
fallback. Prompt/few-shot selection uses development/validation only; model
selection precedes LoRA, and the final test groups stay untouched.
"""
    args.output.mkdir(parents=True, exist_ok=False)
    for name in payloads:
        shutil.copyfile(args.source / (name + ".zip"), args.output / (name + ".zip"))
    for name, content in top.items():
        (args.output / name).write_bytes(content)
    metadata = json.loads(args.metadata.read_bytes())
    metadata["description"] = (
        "Private REVIEWED PARTIAL CORPUS: 232 unique candidate IDs from 78 sources; "
        "144 ready code targets, 62 blocked conversations and 26 inspections. "
        "644 applicable task views passed agent semantic review; 52 inspection writer views are N/A. "
        "D01 contains 204 current IDs with preserved F01 history. D02 adds 28 bilingual "
        "CloudFormation baseline-adoption descendants and zero independent groups. "
        "Browse index.csv for input -> blueprint -> plan -> code by ID; "
        "blueprint_summary.csv and review-status.csv expose readiness and all three task decisions. "
        "All 2,907 sealed packet files and original archives are preserved unchanged. "
        "Source dispositions exclude five CFN lineages and quarantine two TF lineages. "
        "71 sources have matched code/pinned grant evidence; seven grants remain unresolved. "
        "0 fully accepted, 0 audited independent groups, no frozen split; "
        "training_ready=false and formal_benchmark_allowed=false. "
        "Source overlap, grouped coverage and release gates remain pending. "
        "No model selected or LoRA trained. Native checks are static; no AWS deployment. "
        "See README.md and dataset-audit.json for scope and source attribution."
    )
    (args.output / "dataset-metadata.json").write_bytes(json_bytes(metadata))
    manifest = dict(files={p.name: sha(p.read_bytes()) for p in args.output.iterdir() if p.name != "dataset-metadata.json"},
        publication_tool_sha256=sha(Path(__file__).read_bytes()), packet_pins={name: dict(zip(
            ("zip_sha256", "content_manifest_sha256", "sealed_files"), pins)) for name, pins in PACKETS.items()},
        sealed_files_preserved=sum(len(data) for data in payloads.values()),
        top_csv_rows={name: len(csv_read(content)) for name, content in top.items() if name.endswith(".csv")},
        unique_candidates=232, training_ready=False, formal_benchmark_allowed=False,
        archive_entries="flat; Kaggle supplies each archive filename stem")
    (args.output / "publication-manifest.json").write_bytes(json_bytes(manifest))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "metadata", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    print(json.dumps(prepare(parser.parse_args()), ensure_ascii=False))


if __name__ == "__main__":
    main()
