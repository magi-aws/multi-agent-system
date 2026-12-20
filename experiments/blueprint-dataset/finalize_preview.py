"""Apply explicit, content-bound agent review decisions to the Kaggle preview."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from blueprint_data import digest, validate_blueprint
from readable import write_json


def semantic_content(row):
    return {
        key: row.get(key)
        for key in (
            "conversation",
            "input_files",
            "blueprint",
            "implementation_plan",
            "reference_project",
        )
    }


def finalize(root, decisions):
    rows = json.loads((root / "metadata/records.json").read_text())
    reviews = {row["id"]: row for row in decisions["records"]}
    if len(reviews) != len(decisions["records"]) or set(reviews) != {
        row["id"] for row in rows
    }:
        raise ValueError(
            "Every preview record needs one explicit double-check decision"
        )
    if decisions.get("scope") != "agent_double_check_readable_preview":
        raise ValueError("Preview-scoped review required")
    required = {
        "schema_and_quotes",
        "semantic_coverage",
        "unknowns_conflicts_readiness",
        "observed_desired_separation",
        "generation_alignment",
    }
    for row in rows:
        review = reviews[row["id"]]
        if review["content_sha256"] != digest(semantic_content(row)):
            raise ValueError("Reviewed content changed: " + row["id"])
        if (
            review["verdict"] != "accept"
            or set(review["checks"]) != required
            or any(value is not True for value in review["checks"].values())
            or not review.get("note")
        ):
            raise ValueError("Incomplete/rejected semantic review: " + row["id"])
        validate_blueprint(row["blueprint"], row["conversation"], row["input_files"])
        has_code = bool(row.get("reference_project"))
        if has_code != row["blueprint"]["ready"]:
            raise ValueError("Preview generation coverage/readiness mismatch")
        if (
            has_code
            and row["reference_project"]["validation"]["native_validate"] != "PASS"
        ):
            raise ValueError("Preview reference lacks native validation")
    for row in rows:
        row.update(
            status="AGENT_DOUBLE_CHECKED_PREVIEW",
            preview_double_check=reviews[row["id"]],
        )
        review_path = root / "review" / (row["id"] + ".json")
        note = json.loads(review_path.read_text())
        note.update(
            status=row["status"],
            double_check=reviews[row["id"]],
            reviewer=decisions["reviewer"],
        )
        write_json(review_path, note)
    write_json(root / "metadata/records.json", rows)
    with (root / "index.csv").open(encoding="utf-8-sig", newline="") as stream:
        index = list(csv.DictReader(stream))
    for row in index:
        row["review_status"] = "AGENT_DOUBLE_CHECKED_PREVIEW"
    with (root / "index.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(index[0]))
        writer.writeheader()
        writer.writerows(index)
    card_path = root / "metadata/dataset-card.json"
    card = json.loads(card_path.read_text())
    card.update(
        preview_double_check_complete=True,
        preview_evaluation_allowed=True,
        development_exposed_families=sorted({row["family"] for row in rows}),
        formal_model_selection_allowed=False,
        full_training_corpus_complete=False,
        training_ready=False,
    )
    write_json(card_path, card)
    write_json(root / "metadata/preview-double-check.json", decisions)
    manifest_path = root / "metadata/content-manifest.json"
    write_json(
        manifest_path,
        {
            str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*"))
            if path.is_file() and path != manifest_path
        },
    )
    return card


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--decisions", type=Path, required=True)
    args = parser.parse_args()
    if not Path(
        "/kaggle/working"
    ).is_dir() or not args.dataset.resolve().is_relative_to(Path("/kaggle/working")):
        raise ValueError("Final preview materialization must run on Kaggle")
    print(
        json.dumps(finalize(args.dataset, json.loads(args.decisions.read_text()))),
        flush=True,
    )
