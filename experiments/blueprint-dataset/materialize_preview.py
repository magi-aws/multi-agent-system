"""Build the readable preview on Kaggle using curated cases and actual native proofs."""

import argparse
import hashlib
import json
from pathlib import Path

from blueprint_data import digest, read_hcl, validate_blueprint
from preview_cases import records
from readable import export, write_json
from targets import implementation_plan, native_project


def canonical(files, source_format):
    return {
        name: read_hcl(content)
        if source_format == "terraform" and name.endswith(".tf")
        else json.loads(content)
        for name, content in files.items()
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=Path, required=True)
    parser.add_argument("--native-cases", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not Path("/kaggle/working").is_dir() or not args.output.resolve().is_relative_to(
        Path("/kaggle/working")
    ):
        raise ValueError("Dataset materialization must run on Kaggle")
    seeds = [json.loads(line) for line in args.seeds.read_text().splitlines() if line]
    by_id = {row["id"]: row for row in seeds}
    native = {
        (row["seed_id"], row["scenario"]): row
        for row in (
            json.loads(line)
            for line in args.native_cases.read_text().splitlines()
            if line
        )
    }
    cases = records(seeds)
    for row in cases:
        blueprint = validate_blueprint(
            row["blueprint"], row["conversation"], row["input_files"]
        )
        if not blueprint["ready"]:
            continue
        seed = by_id[row["seed_id"]]
        assert blueprint["region"] == seed["source_region"]
        scenario = "code_edit" if row["scenario"] == "code_edit" else "complete_request"
        proof = native[(row["seed_id"], scenario)]
        if proof["native_validate"] != "PASS":
            raise ValueError("Reference lacks an actual passing native check")
        project = native_project(seed, blueprint)
        if canonical(project["files"], seed["source_format"]) != canonical(
            proof["validated_files"], seed["source_format"]
        ):
            raise ValueError(
                "Curated target differs from the native-validated reference"
            )
        project["files"] = proof["validated_files"]
        project["validation"] = {
            key: proof[key]
            for key in ("parse", "native_validate", "deploy", "aws_api_calls")
        }
        row["reference_project"] = project
        row["implementation_plan"] = implementation_plan(blueprint, project)
        row["native_proof"] = {
            "kernel": "phanmnhtn/magi-aws-blueprint-native-checks-20261220/2",
            "source_case": [row["seed_id"], scenario],
            "native_record_sha256": digest(proof),
            "reference_files_sha256": digest(project["files"]),
            "validation": project["validation"],
        }
    materialized = export(cases, args.output)
    summary = {
        "schema": "magi.readable-blueprint-preview.v1",
        "records": len(materialized),
        "ready_cases": sum(row["blueprint"]["ready"] for row in materialized),
        "code_references": sum(
            bool(row.get("reference_project")) for row in materialized
        ),
        "label_origin": "agent_authored_curated_preview",
        "model_calls": 0,
        "independent_human_review": False,
        "preview_double_check_complete": False,
        "full_training_corpus_complete": False,
        "training_ready": False,
        "formal_model_selection_allowed": False,
        "purpose": "human_readable_preview_and_requested_trial_evaluation",
        "seeds_sha256": hashlib.sha256(args.seeds.read_bytes()).hexdigest(),
        "native_cases_sha256": hashlib.sha256(
            args.native_cases.read_bytes()
        ).hexdigest(),
    }
    write_json(args.output / "metadata/dataset-card.json", summary)
    write_json(
        args.output / "metadata/content-manifest.json",
        {
            str(path.relative_to(args.output)): hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
            for path in sorted(args.output.rglob("*"))
            if path.is_file()
        },
    )
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
