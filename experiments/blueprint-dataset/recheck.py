"""Reconstruct every candidate from its pinned construction snapshot before review."""

import argparse
import hashlib
import importlib.util
import json
import sys
from collections import Counter
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace


def core(blueprint):
    value = deepcopy(blueprint)
    value.pop("evidence")
    for conflict in value["conflicts"]:
        conflict.pop("evidence")
    return value


def check_row(row, seed, contract):
    """Verify construction fidelity; conversation meaning still needs final review."""
    if row["seed_id"] != seed["id"] or row["family"] != seed["family"]:
        raise ValueError("Candidate has the wrong source or family")
    if row["construction_method"] != "fixed_blueprint_fact_composition_v2":
        raise ValueError("Unsupported construction method; separate review required")
    planned = contract.assignment(seed, row["language"], row["scenario"])
    if core(row["blueprint"]) != core(planned["blueprint"]):
        raise ValueError(
            "Candidate blueprint differs from its fixed source-derived target"
        )
    if row["input_files"] != planned["input_files"]:
        raise ValueError("Candidate changed its visible attached source files")
    if [message["role"] for message in row["conversation"]] != planned[
        "expected_roles"
    ]:
        raise ValueError("Conversation roles differ from the scenario")
    quotes = {}
    for fact in planned["facts"]:
        evidence = (
            row["blueprint"]["evidence"]
            if fact["conflict_index"] is None
            else row["blueprint"]["conflicts"][0]["evidence"]
        )
        matching = [
            item
            for item in evidence
            if item["path"] == fact["path"]
            and item["source"] == fact["required_source"]
        ]
        # Region values are canonical identifiers in this construction protocol.
        # Both contradictory choices must have separate supporting quotations.
        if fact["path"] == "/region" and isinstance(fact["value"], str):
            matching = [item for item in matching if fact["value"] in item["quote"]]
        if not matching:
            raise ValueError("Missing planned fact quotation: " + fact["path"])
        quotes[fact["id"]] = {key: matching[0][key] for key in ("source", "quote")}
    # Reuse the frozen construction checks for quote provenance, missing-answer
    # leakage, short follow-up shape, JSON pointers and readiness consistency.
    contract.finish_assignment(
        planned, {"conversation": row["conversation"], "quotes": quotes}
    )
    expected_file_evidence = [
        item
        for item in planned["blueprint"]["evidence"]
        if item["source"].startswith("file:")
    ]
    if any(item not in row["blueprint"]["evidence"] for item in expected_file_evidence):
        raise ValueError("Candidate dropped its observed-code evidence")
    return {
        "fixed_blueprint": "PASS",
        "visible_files": "PASS",
        "planned_fact_quotes": "PASS",
        "planned_fact_count": len(planned["facts"]),
        "semantic_meaning": "PENDING_FINAL_REVIEW",
        "human_review": False,
    }


def generation_context_issues(
    seed, data, *, visible_files=None, baseline_adopted=False
):
    """Detect source behavior omitted by the prototype neutral graph.

    Intake can remain valid while these native reference targets are withheld.
    An original source file is construction provenance, not visible user input.
    """
    if baseline_adopted is True and visible_files == seed["files"]:
        return []  # The user explicitly adopted the visible file as the baseline.
    if seed.get("provenance", {}).get("origin") == "agent_authored_neutral_bridge_v1":
        return []  # Explicit authored bindings still need native/semantic review.
    graph = data.read_source(next(iter(seed["files"].values())), seed["source_format"])
    parsed, issues = graph["parsed"], []
    if seed["source_format"] == "terraform":
        if set(parsed) - {"resource", "terraform", "provider", "variable"}:
            issues.append("Non-resource Terraform blocks are absent from the blueprint")
        for block in parsed.get("terraform", []):
            if set(block) - {"required_providers", "required_version"}:
                issues.append(
                    "Backend/cloud Terraform behavior is absent from the blueprint"
                )
        for block in parsed.get("provider", []):
            for name, body in block.items():
                if name != "aws" or set(body) - {"region"}:
                    issues.append(
                        "Provider behavior other than region is absent from the blueprint"
                    )
        for block in parsed.get("variable", []):
            for name, body in block.items():
                if set(body) - {"type", "description", "sensitive"}:
                    issues.append(
                        "Variable defaults/constraints are absent from the blueprint: "
                        + name
                    )
    else:
        if set(parsed) - {
            "AWSTemplateFormatVersion",
            "Description",
            "Resources",
            "Parameters",
        }:
            issues.append(
                "CloudFormation top-level behavior is absent from the blueprint"
            )
        for name, body in parsed.get("Parameters", {}).items():
            if set(body) - {"Type", "Description", "NoEcho"}:
                issues.append(
                    "Parameter defaults/constraints are absent from the blueprint: "
                    + name
                )
        for name, body in parsed["Resources"].items():
            if set(body) - {"Type", "Properties", "DependsOn"}:
                issues.append(
                    "Resource policies outside Properties are absent from the blueprint: "
                    + name
                )
    return issues


def load_snapshot(root, manifest_path, expected_sha256):
    payload = manifest_path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError("Input manifest does not match the pinned notebook manifest")
    manifest = json.loads(payload)
    if not {"blueprint_data.py", "supervision.py"}.issubset(manifest["source_hashes"]):
        raise ValueError("Construction helpers are missing from the pinned manifest")
    for name, expected in manifest["source_hashes"].items():
        candidate = root / name
        target = candidate.resolve()
        if not target.is_relative_to(root.resolve()) or candidate.is_symlink():
            raise ValueError("Unsafe source snapshot path")
        if hashlib.sha256(target.read_bytes()).hexdigest() != expected:
            raise ValueError("Construction source hash mismatch: " + name)
    modules = {}
    previous = {
        name: sys.modules.get(name) for name in ("blueprint_data", "supervision")
    }
    try:
        for name in ("blueprint_data", "supervision"):
            spec = importlib.util.spec_from_file_location(name, root / (name + ".py"))
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            modules[name] = module
    finally:
        for name, module in previous.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
    return SimpleNamespace(
        supervision=modules["supervision"], data=modules["blueprint_data"]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--examples", type=Path, required=True)
    parser.add_argument("--seeds", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--input-manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    contract = load_snapshot(
        args.source_root, args.input_manifest, args.manifest_sha256
    )
    seeds = {
        row["id"]: row
        for row in (
            json.loads(line) for line in args.seeds.read_text().splitlines() if line
        )
    }
    rows = [json.loads(line) for line in args.examples.read_text().splitlines() if line]
    args.output.mkdir(parents=True, exist_ok=False)
    seen, results = set(), []
    for row in rows:
        result = {"id": row.get("id"), "status": "QUARANTINED", "training_ready": False}
        try:
            if row["id"] in seen:
                raise ValueError("Duplicate record ID")
            seen.add(row["id"])
            if row["status"] != "MACHINE_REVIEW_ACCEPTED":
                raise ValueError("Did not pass the recorded machine-review gate")
            seed = seeds[row["seed_id"]]
            result.update(check_row(row, seed, contract.supervision))
            if row["blueprint"]["ready"]:
                issues = generation_context_issues(
                    seed,
                    contract.data,
                    visible_files=row["input_files"],
                    baseline_adopted=row["blueprint"]["constraints"].get(
                        "baseline_adopted"
                    )
                    is True,
                )
                result["generation_context_issues"] = issues
                result["generation_reference_status"] = (
                    "WITHHELD_UNREPRESENTED_SOURCE_CONTEXT"
                    if issues
                    else "PENDING_NATIVE_AND_SEMANTIC_REVIEW"
                )
            result["status"] = "CONSTRUCTION_RECHECK_PASSED_PENDING_FINAL_REVIEW"
        except (ValueError, KeyError, TypeError, IndexError) as error:
            result["reason"] = str(error)
        results.append(result)
    (args.output / "construction-recheck.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in results)
    )
    summary = {
        "records_checked": len(rows),
        "counts": dict(Counter(row["status"] for row in results)),
        "examples_sha256": hashlib.sha256(args.examples.read_bytes()).hexdigest(),
        "cohort_sha256": hashlib.sha256(args.seeds.read_bytes()).hexdigest(),
        "input_manifest_sha256": args.manifest_sha256,
        "semantic_review_complete": False,
        "split_freeze_allowed": False,
        "benchmark_allowed": False,
        "training_ready": False,
    }
    (args.output / "construction-recheck-manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2)
    )
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
