"""Audit the complete pinned Terraform training source before selecting new seeds.

Run collection on the VM or Kaggle. This never executes upstream IaC, creates
labels, clears rights/overlap gates, or treats repository/shape counts as groups.
"""

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen

import blueprint_data
from collect import HF_REVISION, acceptable
from recheck import generation_context_issues


DATASET = "SASVAAI/terraform-multicloud"
TRAIN_SIZE = 241_099_954
TRAIN_SHA256 = "229db17145be4d90bac2f10dd947d8e6e26cef15695e5aac008466f62a9161da"
TREE_URL = f"https://huggingface.co/api/datasets/{DATASET}/tree/{HF_REVISION}/data"
BASE_URL = f"https://huggingface.co/datasets/{DATASET}/resolve/{HF_REVISION}/"
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
REJECTIONS = {
    "NOT_AWS", "DECLARED_LICENSE_OUTSIDE_PROFILE", "INVALID_REPOSITORY",
    "DECLARED_TYPES_OUTSIDE_V1_REGISTRY", "MISSING_ORIGINAL_PAIR_FIELDS",
    "MODULE_GRAPH_REQUIRES_PROJECT_CONTEXT", "ALREADY_IN_SOURCE_BANK",
    "DUPLICATE_PARSED_PROGRAM_IN_NEW_SOURCE", "Seed outside pilot context/graph limits",
    "Too many properties for first pilot", "Benchmark code collision",
    "Potential embedded credentials", "External/dynamic context needs a project-aware collection pass",
}


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def save_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def download(url, path, limit):
    """Bound bytes and preserve partial downloads as explicitly incomplete files."""
    partial = path.with_name(path.name + ".partial")
    size, digest = 0, hashlib.sha256()
    with urlopen(Request(url, headers={"User-Agent": "magi-source-audit/1.0"}), timeout=90) as response:
        with partial.open("xb") as stream:
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise ValueError("Download exceeds explicit byte limit")
                digest.update(chunk)
                stream.write(chunk)
    partial.rename(path)
    return {"bytes": size, "sha256": digest.hexdigest(), "url": url}


def verify_file(path, size, expected):
    digest, observed = hashlib.sha256(), 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            observed += len(chunk)
    if observed != size or digest.hexdigest() != expected:
        raise ValueError("Snapshot size/checksum mismatch: " + path.name)


def snapshot(output):
    output.mkdir(parents=True, exist_ok=False)
    tree = download(TREE_URL, output / "data-tree.json", 2_000_000)
    entries = json.loads((output / "data-tree.json").read_bytes())
    train = next(row for row in entries if row.get("path") == "data/train.jsonl")
    if train.get("size") != TRAIN_SIZE or train.get("lfs", {}).get("oid") != TRAIN_SHA256:
        raise ValueError("Pinned upstream training object changed")
    readme = download(BASE_URL + "README.md", output / "README.upstream.md", 1_000_000)
    data = download(BASE_URL + "data/train.jsonl", output / "train.jsonl", TRAIN_SIZE)
    verify_file(output / "train.jsonl", TRAIN_SIZE, TRAIN_SHA256)
    result = {
        "schema": "magi.terraform-source-snapshot.v1",
        "dataset": DATASET, "revision": HF_REVISION, "upstream_split": "train",
        "state": "COMPLETE_PINNED_SOURCE_NOT_TRAINING_LABELS",
        "files": {"data-tree.json": tree, "README.upstream.md": readme, "train.jsonl": data},
        "training_ready": False,
    }
    save_json(output / "snapshot.json", result)
    return result


def benchmark_fingerprints(manifest_path, benchmark_root):
    """Use retained, hash-checked evaluation sources only as exclusion evidence."""
    manifest = json.loads(manifest_path.read_bytes())
    fingerprints, reports = set(), []
    if {row["source"] for row in manifest["datasets"]} != {"iac-eval", "multi-iac-eval"}:
        raise ValueError("Both original exclusion datasets are required")
    for item in manifest["datasets"]:
        path = benchmark_root / (item["source"] + ".csv")
        payload = path.read_bytes()
        if sha(payload) != item["sha256"]:
            raise ValueError("External benchmark checksum mismatch")
        rows = list(csv.DictReader(payload.decode("utf-8-sig").splitlines(keepends=True)))
        if len(rows) != item["records"]:
            raise ValueError("External benchmark row count mismatch")
        counts = Counter()
        for row in rows:
            if item["source"] == "iac-eval":
                cells = [row.get("Reference output", "")]
            elif row.get("type") == "terraform":
                cells = [row.get(key, "") for key in ("initial", "expected")]
            else:
                continue
            for code in cells:
                if not code.strip():
                    continue
                counts["nonempty_cells"] += 1
                if code.startswith("```"):
                    code = "\n".join(code.splitlines()[1:-1])
                try:
                    fingerprints.add(blueprint_data.code_fingerprint(code, "terraform"))
                    counts["parsed_cells"] += 1
                except Exception:
                    # A malformed external program remains an unresolved screen.
                    counts["parse_failure_cells"] += 1
        reports.append({"source": item["source"], "sha256": sha(payload), "rows": len(rows), **counts})
    return fingerprints, reports


def candidate(row, raw, line_number, exclusions):
    if row.get("provider_family") != "aws":
        raise ValueError("NOT_AWS")
    if row.get("license") not in {"MIT", "Apache-2.0"}:
        raise ValueError("DECLARED_LICENSE_OUTSIDE_PROFILE")
    if not REPO.fullmatch(row.get("repo", "")):
        raise ValueError("INVALID_REPOSITORY")
    if not isinstance(row.get("resource_types"), list) or not set(row["resource_types"]) <= set(blueprint_data.NATIVE_TYPES):
        raise ValueError("DECLARED_TYPES_OUTSIDE_V1_REGISTRY")
    if not all(isinstance(row.get(key), str) for key in ("instruction", "input", "output", "file_path")):
        raise ValueError("MISSING_ORIGINAL_PAIR_FIELDS")
    code = row["output"]
    parsed, fingerprint = acceptable(code, "terraform", exclusions)
    if parsed["parsed"].get("module"):
        raise ValueError("MODULE_GRAPH_REQUIRES_PROJECT_CONTEXT")
    shape = blueprint_data.digest(sorted((r["type"], sorted(r["properties"])) for r in parsed["resources"]))
    return {
        "id": "tf-" + fingerprint[:16], "source_format": "terraform",
        "artifact_scope": "source_file_fragment", "files": {"main.tf": code},
        "source_request": {"instruction": row["instruction"], "input": row["input"]},
        "source_graph": {k: v for k, v in parsed.items() if k != "parsed"},
        "provenance": {
            "dataset": DATASET, "dataset_revision": HF_REVISION, "split": "train",
            "line_number": line_number, "repo": row["repo"], "file_path": row["file_path"],
            "declared_code_license": row["license"], "dataset_license": "CC-BY-4.0",
            "signature": row.get("signature"), "source_url": BASE_URL + "data/train.jsonl",
            "source_row_sha256": sha(raw), "source_code_sha256": sha(code.encode()),
            "upstream_commit": None, "license_verification": "dataset-declared; upstream grant/NOTICE pending",
        },
        "family": "aws-graph:" + shape[:16], "source_repository_group": row["repo"],
        "fingerprint": fingerprint,
        "checks": {"parse": "PASS", "terraform_validate": "NOT_RUN", "deploy": "NOT_RUN"},
    }


def discover_rows(lines, known, exclusions, audit_stream):
    """Read to actual EOF; selection limits never truncate the source census."""
    known_ids = {r["id"] for r in known}
    known_repos = {r["source_repository_group"] for r in known}
    known_shapes = {r["family"] for r in known}
    found, seen, counts, formats = [], set(), Counter(), Counter()
    for line_number, raw in enumerate(lines, 1):
        counts["source_rows"] += 1
        entry = {"line_number": line_number, "source_row_sha256": sha(raw)}
        try:
            row = json.loads(raw)
            formats[str(row.get("provider_family", "MISSING"))] += 1
            seed = candidate(row, raw, line_number, exclusions)
            entry["id"] = seed["id"]
            if seed["id"] in known_ids:
                raise ValueError("ALREADY_IN_SOURCE_BANK")
            if seed["fingerprint"] in seen:
                raise ValueError("DUPLICATE_PARSED_PROGRAM_IN_NEW_SOURCE")
            seen.add(seed["fingerprint"])
            entry["status"] = "PARSE_SCREENED_PENDING_SOURCE_AND_SEMANTIC_REVIEW"
            seed["discovery"] = {
                "repository_in_existing_bank": seed["source_repository_group"] in known_repos,
                "property_shape_in_existing_bank": seed["family"] in known_shapes,
                "generation_context_issues": generation_context_issues(seed, blueprint_data),
                "native_validation": "NOT_RUN", "source_rights": "PENDING",
                "semantic_overlap": "PENDING", "request_code_alignment": "PENDING",
                "independent_group": None, "training_ready": False,
            }
            found.append(seed)
        except Exception as error:
            # Bound diagnostics: no source code, credentials, or prompt text in logs.
            entry["status"] = "REJECTED_OR_ALREADY_KNOWN"
            message = str(error)
            entry["reason"] = message if message in REJECTIONS else "PARSER_OR_CONTEXT_ERROR/" + type(error).__name__
            counts["reason:" + entry["reason"]] += 1
        counts[entry["status"]] += 1
        audit_stream.write(json.dumps(entry) + "\n")
    return found, {"census": dict(counts), "provider_families": dict(formats), "reached_eof": True}


def selection(candidates, known, limit):
    """Prioritize new repositories/types; every chosen file remains a fragment."""
    old_types = {r["type"] for s in known for r in s["source_graph"]["resources"]}
    def priority(s):
        types = {r["type"] for r in s["source_graph"]["resources"]}
        d = s["discovery"]
        return (d["repository_in_existing_bank"], -len(types - old_types), d["property_shape_in_existing_bank"], len(d["generation_context_issues"]), -len(types), -len(s["source_graph"]["resources"]), s["id"])
    chosen, repos = [], set()
    for seed in sorted(candidates, key=priority):
        repo = seed["source_repository_group"]
        if repo in repos:
            continue
        repos.add(repo)
        chosen.append(seed)
        if len(chosen) >= limit:
            break
    return chosen


def scan(args):
    if args.limit < 1:
        raise ValueError("Selection limit must be positive")
    record = json.loads((args.snapshot / "snapshot.json").read_bytes())
    if record.get("revision") != HF_REVISION or record.get("upstream_split") != "train":
        raise ValueError("Wrong upstream partition/revision")
    verify_file(args.snapshot / "train.jsonl", TRAIN_SIZE, TRAIN_SHA256)
    known_payload = args.known_seeds.read_bytes()
    if sha(known_payload) != args.known_seeds_sha256:
        raise ValueError("Existing source bank checksum mismatch")
    known = [json.loads(line) for line in known_payload.splitlines() if line]
    manifest_payload = args.benchmark_manifest.read_bytes()
    if sha(manifest_payload) != args.benchmark_manifest_sha256:
        raise ValueError("Benchmark manifest checksum mismatch")
    fps, external = benchmark_fingerprints(args.benchmark_manifest, args.benchmark_root)
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.snapshot / "train.jsonl").open("rb") as source, (args.output / "row-audit.jsonl").open("x") as audit:
        candidates, census = discover_rows(source, known, {("terraform", f) for f in fps}, audit)
    chosen = selection(candidates, known, args.limit)
    for name, seeds in [("all-candidates.jsonl", candidates), ("selected-seeds.jsonl", chosen)]:
        with (args.output / name).open("x", encoding="utf-8") as stream:
            for seed in seeds:
                stream.write(json.dumps(seed, ensure_ascii=False) + "\n")
    chosen_ids = {s["id"] for s in chosen}
    with (args.output / "index.csv").open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=["id", "selected", "repository", "upstream_path", "line_number", "canonical_types", "resource_count", "existing_repository", "existing_property_shape", "context_flags", "input_path", "code_path", "training_ready"])
        writer.writeheader()
        for seed in candidates:
            selected = seed["id"] in chosen_ids
            if selected:
                code = args.output / "code" / seed["id"] / "main.tf"
                code.parent.mkdir(parents=True)
                code.write_text(seed["files"]["main.tf"], encoding="utf-8")
                prompt = args.output / "input" / (seed["id"] + ".json")
                prompt.parent.mkdir(exist_ok=True)
                save_json(prompt, seed["source_request"])
            writer.writerow({"id": seed["id"], "selected": selected, "repository": seed["source_repository_group"], "upstream_path": seed["provenance"]["file_path"], "line_number": seed["provenance"]["line_number"], "canonical_types": ";".join(sorted({r["type"] for r in seed["source_graph"]["resources"]})), "resource_count": len(seed["source_graph"]["resources"]), "existing_repository": seed["discovery"]["repository_in_existing_bank"], "existing_property_shape": seed["discovery"]["property_shape_in_existing_bank"], "context_flags": len(seed["discovery"]["generation_context_issues"]), "input_path": f"input/{seed['id']}.json" if selected else "", "code_path": f"code/{seed['id']}/main.tf" if selected else "", "training_ready": False})
    report = {
        "schema": "magi.terraform-source-expansion.v1", "source_revision": HF_REVISION,
        "source_bytes": TRAIN_SIZE, "source_sha256": TRAIN_SHA256,
        "known_seed_sha256": sha(known_payload), "benchmark_manifest_sha256": sha(manifest_payload),
        "source_script_sha256": sha(Path(__file__).read_bytes()),
        **census, "external_exact_parse_screen": external,
        "candidate_programs": len(candidates), "candidate_repositories": len({s['source_repository_group'] for s in candidates}),
        "selected": len(chosen), "selected_repository_counts": dict(Counter(str(s['discovery']['repository_in_existing_bank']) for s in chosen)),
        "selected_type_occurrences": dict(Counter(r['type'] for s in chosen for r in s['source_graph']['resources'])),
        "selected_property_shapes": len({s['family'] for s in chosen}),
        "accepted_records": 0, "audited_independent_groups": 0, "training_ready": False,
        "notes": "Original requests can themselves be synthetic. Complete raw source census; selected files remain fragments. Exact parse exclusions do not clear semantic overlap, parse failures, rights, dependency context, or grouping. Upstream train is not a frozen MAGI split.",
    }
    save_json(args.output / "report.json", report)
    (args.output / "README.md").write_text("# Nguồn Terraform bổ sung, chưa có nhãn\n\nXem index.csv, input/<id>.json và code/<id>/main.tf. Chưa có blueprint, native proof hay semantic review. Không dùng để train/benchmark trước khi hoàn tất rights, overlap, full-context và review theo checklist. Shape/repo không phải independent group.\n", encoding="utf-8")
    save_json(args.output / "content-manifest.json", {str(p.relative_to(args.output)): sha(p.read_bytes()) for p in sorted(args.output.rglob("*")) if p.is_file()})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    snap = sub.add_parser("snapshot")
    snap.add_argument("--output", type=Path, required=True)
    audit = sub.add_parser("scan")
    for key in ["snapshot", "known-seeds", "benchmark-manifest", "benchmark-root", "output"]:
        audit.add_argument("--" + key, type=Path, required=True)
    for key in ["known-seeds-sha256", "benchmark-manifest-sha256"]:
        audit.add_argument("--" + key, required=True)
    audit.add_argument("--limit", type=int, default=256)
    args = parser.parse_args()
    result = snapshot(args.output) if args.operation == "snapshot" else scan(args)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
