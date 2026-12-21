"""Add the 32 independently final-reviewed pilot cases to immutable v7 evidence."""

import argparse
from collections import Counter
import json
from pathlib import Path
import shutil

from prepare_expansion_publication import (
    TASKS, csv_bytes, csv_read, encoded, final_check, json_bytes,
    load_packet, prefix_paths, sha,
)

PREVIOUS = "df3887897048961fb8a8b045102e9ae0b704295fe466f324c45ddb508914738c"
FIRST = {
    "dialog": "3c74848aee4ab52de150ebfe67e1232fee2ad3a942589140e5c1581d08a83644",
    "positive": "6286ab4bf3374ed052ef8136f2c3724cc7c26a421a3ba7be2350342c35431135",
}


def prepare(args):
    previous_raw = (args.previous / "publication-manifest.json").read_bytes()
    if sha(previous_raw) != PREVIOUS:
        raise ValueError("Expected the verified v7 publication")
    previous = json.loads(previous_raw)
    if set(previous["files"]) | {"publication-manifest.json", "dataset-metadata.json"} != {p.name for p in args.previous.iterdir()}:
        raise ValueError("Unbound base publication file")
    for name, digest in previous["files"].items():
        if sha((args.previous / name).read_bytes()) != digest:
            raise ValueError("Base publication changed: " + name)
    result_raw = args.pilot_result.read_bytes()
    if sha(result_raw) != args.pilot_result_sha256:
        raise ValueError("Pilot handoff result changed")
    result = json.loads(result_raw)
    if result["status"] != "SEALED_FRESH_FINAL_REVIEW_PILOT" or result["records"] != 32 or result["task_pass"] != 96 or result["training_ready"]:
        raise ValueError("Incomplete pilot final review")
    payloads, audits = {}, {}
    for name, pin in FIRST.items():
        artifact = result["packets"][name]
        if artifact["audit"]["first_pin"] != pin or artifact["audit"]["final_pin"] != pin:
            raise ValueError("Reviewed pilot payload changed")
        data = load_packet(getattr(args, name), artifact["zip_sha256"], artifact["content_manifest_sha256"], artifact["files"])
        audit = final_check(data, "paired-pilot-" + name)
        if audit["rows"] != 16 or audit["task_decisions"] != {"PASS": 48}:
            raise ValueError("Unexpected pilot case/view scope")
        runtime = json.loads(data["external-review/reviewer.json"])["runtime_context"]
        if runtime["context_id"] != "/root/pilot_final_" + name:
            raise ValueError("Unexpected independent reviewer context")
        payloads[name], audits[name] = data, audit

    args.output.mkdir(parents=True, exist_ok=False)
    for name in previous["files"]:
        shutil.copyfile(args.previous / name, args.output / name)
    index = csv_read((args.previous / "index.csv").read_bytes())
    summaries = csv_read((args.previous / "blueprint_summary.csv").read_bytes())
    gates = csv_read((args.previous / "gates.csv").read_bytes())
    sources = {r["source"]: r for r in csv_read((args.previous / "source-dispositions.csv").read_bytes())}
    for name, data in payloads.items():
        label = "paired-pilot-" + name
        shutil.copyfile(getattr(args, name), args.output / (label + ".zip"))
        rows = csv_read(data["index.csv"])
        records = {r["id"]: r for r in map(json.loads, data["metadata/records.jsonl"].splitlines())}
        for row in rows:
            record = records[row["id"]]
            seed = json.loads(data["provenance/" + row["source"] + "/seed.json"])
            if row["accepted"] != "False" or any(row[t] != "PASS" for t in TASKS):
                raise ValueError("Unexpected pilot task approval")
            row.update(batch="PILOT_" + name.upper(), entry_point="conversation", eligible="False", training_ready="False",
                family=seed["family"], hold_group=row["lineage"],
                source_file="provenance/" + row["source"] + "/seed.json", rights="provenance/" + row["source"] + "/rights.json")
            prefixed = prefix_paths([row], data, label)[0]
            prefixed.update(source_disposition=sources[row["source"]]["disposition"], packet=label)
            index.append(prefixed)
            gold = record["gold"]
            summaries.append(dict(id=row["id"], intent=gold["intent"], region=gold["region"] or "", types=row["types"],
                resources=len(gold["resources"]), observed=len(gold["observed_resources"]), constraints=", ".join(sorted(gold["constraints"])),
                questions=len(gold["questions"]), conflicts=len(gold["conflicts"]), proposals=len(gold["proposals"]), ready=gold["ready"], blueprint=prefixed["blueprint"]))
        gates.extend(dict(packet=label, **r) for r in csv_read(data["gates.csv"]))
    index.sort(key=lambda r: r["id"])
    if len(index) != 264 or len({r["id"] for r in index}) != 264:
        raise ValueError("Combined inventory differs from reviewed 264 IDs")
    if sum(bool(r["code"]) for r in index) != 160 or sum(r["scenario"] == "inspect" for r in index) != 26:
        raise ValueError("Combined code/inspection scope mismatch")
    task_statuses = {t: dict(Counter(r[t] for r in index)) for t in TASKS}
    if task_statuses != {TASKS[0]: {"PASS": 264}, TASKS[1]: {"PASS": 238, "NOT_APPLICABLE": 26}, TASKS[2]: {"PASS": 238, "NOT_APPLICABLE": 26}}:
        raise ValueError("Combined task outcomes mismatch")
    status_fields = ["id", "packet", "ready", "review_status", *TASKS, "source_disposition", "eligible", "accepted", "training_ready", "review"]
    tables = {
        "index.csv": index, "blueprint_summary.csv": summaries, "gates.csv": gates,
        "review-status.csv": [{key: r[key] for key in status_fields} for r in index],
        "format-readiness-coverage.csv": [dict(format=f, ready=r, scenario=s, count=n) for (f, r, s), n in sorted(Counter((r["format"], r["ready"], r["scenario"]) for r in index).items())],
    }
    for name, rows in tables.items():
        (args.output / name).write_bytes(csv_bytes(rows))
    (args.output / "pilot-final-handoff-result.json").write_bytes(result_raw)
    pins = dict(previous["packet_pins"])
    for name, info in result["packets"].items():
        pins["paired-pilot-" + name] = dict(zip_sha256=info["zip_sha256"], content_manifest_sha256=info["content_manifest_sha256"], sealed_files=info["files"])
    sealed_count = sum(p["sealed_files"] for p in pins.values())
    audit = json.loads((args.previous / "dataset-audit.json").read_bytes())
    audit.update(version="magi.paired.review.pilot-final.v1", unique_candidates=264, ready_code_targets=160, blocked=78, inspect=26,
        applicable_task_views=740, task_statuses=task_statuses, sealed_files_preserved=sealed_count,
        pilot_final_reviews={"records": 32, "views": 96, "semantic_PASS": 368, "semantic_NOT_APPLICABLE": 48,
            "runtime_contexts": result["reviewer_contexts"], "payloads_unchanged": True, "native_runs_reused": 8},
        i01_historical_status_note="I01's immutable report describes these same pilot payloads as unreviewed at that earlier checkpoint. Their 32/96 semantic final decisions are now in the two pilot packets; exclusions and semantic-overlap holds remain.")
    audit["source_packet_audits"].update({"paired-pilot-" + n: a for n, a in audits.items()})
    (args.output / "dataset-audit.json").write_bytes(json_bytes(audit))
    readme = f"""# AWS requirement / blueprint / code review corpus

**264 candidate IDs, zero fully accepted.** See index.csv, input, blueprint,
code, plan and per-case review paths. There are 160 ready code targets,
78 blocked dialogues and 26 inspection cases: 740 applicable task views PASS
and 52 inspection writer views N/A. Files are grouped in sealed packets;
CSV paths resolve after Kaggle unpacks each archive under its filename stem.

The added 32 pilot cases were independently double-checked in two fresh
controller reviewer contexts. All 96 views passed; 368 applicable semantic
checks passed and 48 code checks were N/A for blocked requests. Payloads did
not change after initial review. Eight full-context-bound static CFN proofs
were reused without rerunning IaC. See external-review and history in each
pilot packet. Reviews are machine-authored, not human gold or deployment proof.

All {sealed_count:,} sealed packet files are preserved byte for byte, including
earlier snapshots and rejected/superseded stages. Current status comes from
this index and final reviews. I01's immutable evidence calls the pilot drafts
unreviewed at its own earlier checkpoint; their current review status changed,
their actual payloads and inherited exclusion holds did not.

All descendants retain source exclusions, quarantines and unresolved rights,
overlap and group holds. Matched grant evidence exists for 71/78 sources;
seven remain unresolved. No audited independent groups, frozen split, formal
model selection or training approval. Format/readiness coverage still needs
CloudFormation blocked dialogues and Terraform complete positives. The 256
new unannotated S01 sources are separate and are not counted in this corpus.

Keep requirement→blueprint, requirement→code and gold-blueprint→code separate.
A diagnostic pipeline must consume the actual predicted blueprint. Resolve
global gates and freeze grouped splits before formal benchmarking; choose
the base model before LoRA. Catalog/production engine support is UNVERIFIED.
"""
    (args.output / "README.md").write_text(readme, encoding="utf-8")
    metadata = json.loads((args.previous / "dataset-metadata.json").read_bytes())
    metadata["description"] = readme
    (args.output / "dataset-metadata.json").write_bytes(json_bytes(metadata))
    inventory = dict(count=264, ids_sha256=sha(encoded(sorted(r["id"] for r in index))), ready_code_targets=160,
        blocked=78, inspect=26, task_statuses=task_statuses)
    manifest = dict(files={p.name: sha(p.read_bytes()) for p in args.output.iterdir() if p.name != "dataset-metadata.json"},
        previous_publication_manifest_sha256=PREVIOUS, publication_tool_sha256=sha(Path(__file__).read_bytes()),
        pilot_result_sha256=sha(result_raw), packet_pins=pins, sealed_files_preserved=sealed_count,
        top_csv_rows={p.name: len(csv_read(p.read_bytes())) for p in args.output.glob("*.csv")},
        unique_candidates=264, index_inventory=inventory, training_ready=False, formal_benchmark_allowed=False,
        archive_entries="flat; Kaggle supplies each archive filename stem")
    (args.output / "publication-manifest.json").write_bytes(json_bytes(manifest))
    return dict(unique_candidates=264, sealed_files_preserved=sealed_count, publication_manifest_sha256=sha((args.output / "publication-manifest.json").read_bytes()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("previous", "pilot-result", "dialog", "positive", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--pilot-result-sha256", required=True)
    print(json.dumps(prepare(parser.parse_args())))


if __name__ == "__main__":
    main()
