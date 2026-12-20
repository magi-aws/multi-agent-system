"""Run a bounded composition pilot, then the corpus only if review gates pass."""

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from audit import audit_corpus
from bridge import bridge_seeds
from label import prepare_jobs
from native_validate import install_terraform, native_check
from supervision import SCENARIOS, assignment
from targets import native_project

HERE = Path(__file__).resolve().parent


def native_preflight(cohort, output):
    """Validate constructed code fixtures without generating or reviewing labels."""
    cache = Path("/kaggle/temp/blueprint-preflight-tools")
    terraform = install_terraform(cache / "terraform")
    (output / "tool-provenance.json").write_text(
        (cache / "terraform/tool-provenance.json").read_text()
    )
    records = []
    for seed in cohort:
        scenarios = ["complete_request"]
        if (
            seed.get("provenance", {}).get("origin")
            == "agent_authored_neutral_bridge_v1"
        ):
            scenarios.append("code_edit")
        for scenario in scenarios:
            result = {
                "seed_id": seed["id"],
                "scenario": scenario,
                "label_generated": False,
            }
            try:
                blueprint = assignment(seed, "en", scenario)["blueprint"]
                project = native_project(seed, blueprint)
                checks = native_check(
                    project,
                    seed["source_format"],
                    cache / "projects" / (seed["id"] + "-" + scenario),
                    terraform,
                    cache / "provider-cache",
                )
                result.update(checks)
                if checks["native_validate"] == "PASS":
                    result["validated_files"] = project["files"]
            except ValueError as error:
                result.update(native_validate="WITHHELD", reason=str(error))
            records.append(result)
            (output / "native-preflight-cases.jsonl").write_text(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records)
            )
            print(
                json.dumps(
                    {
                        key: value
                        for key, value in result.items()
                        if key in {"seed_id", "scenario", "native_validate", "reason"}
                    }
                ),
                flush=True,
            )
    bridge_cases = [
        row
        for row in records
        if row["seed_id"].startswith("bridge-")
        and row["scenario"] == "complete_request"
    ]
    summary = {
        "total_cases": len(records),
        "native_pass": sum(row["native_validate"] == "PASS" for row in records),
        "authored_complete_projects": len(bridge_cases),
        "authored_complete_pass": sum(
            row["native_validate"] == "PASS" for row in bridge_cases
        ),
        "api_calls": 0,
        "labels_generated": 0,
        "benchmark_started": False,
        "training_started": False,
        "deploy": "NOT_RUN",
    }
    (output / "native-preflight.json").write_text(json.dumps(summary, indent=2))
    return summary


def compose_cohort(source_rows):
    """Keep source-backed examples and paired authored projects distinguishable."""
    checked, rejected = prepare_jobs(source_rows, 32, ["vi"], ["complete_request"])
    eligible = [job[0] for job in checked]
    real = {
        fmt: [row for row in eligible if row["source_format"] == fmt][:8]
        for fmt in ("terraform", "cloudformation")
    }
    authored = bridge_seeds()
    groups = [
        real["terraform"],
        real["cloudformation"],
        [row for row in authored if row["source_format"] == "terraform"],
        [row for row in authored if row["source_format"] == "cloudformation"],
    ]
    cohort = [
        group[position]
        for position in range(8)
        for group in groups
        if position < len(group)
    ]
    selected = {row["id"] for row in cohort}
    return cohort, {
        "real_source_count": sum(len(rows) for rows in real.values()),
        "authored_source_count": len(authored),
        "source_rejections": rejected,
        "eligible_not_selected": [
            row["id"] for row in eligible if row["id"] not in selected
        ],
        "selection": "First eight eligible sources per format, interleaved with eight authored cross-format pairs; paired families must remain in one final split",
        "not_independent_labels": True,
    }


def run_batch(
    seeds: Path,
    output: Path,
    seed_limit: int,
    max_calls: int,
    teacher_model="deepseek-flash",
    review_model="deepseek-v4-pro",
):
    subprocess.run(
        [
            sys.executable,
            str(HERE / "label.py"),
            "--seeds",
            str(seeds),
            "--output",
            str(output / "labels"),
            "--seed-limit",
            str(seed_limit),
            "--max-calls",
            str(max_calls),
            "--method",
            "composed_v2",
            "--model",
            teacher_model,
            "--scenarios",
            *SCENARIOS,
            "--languages",
            "vi",
            "en",
        ],
        check=True,
    )
    subprocess.run(
        [
            sys.executable,
            str(HERE / "review.py"),
            "--examples",
            str(output / "labels/examples.jsonl"),
            "--output",
            str(output / "review"),
            "--max-calls",
            str(max_calls),
            "--model",
            review_model,
        ],
        check=True,
    )
    label = json.loads((output / "labels/label-manifest.json").read_text())
    review = json.loads((output / "review/review-manifest.json").read_text())
    if label["examples"] == 0:
        raise ValueError("Empty composition batch")
    return {
        "examples": label["examples"],
        "structurally_valid": label["structurally_valid"],
        "machine_accepted": review["machine_accepted"],
        "structural_fraction": label["structurally_valid"] / label["examples"],
        "machine_acceptance_fraction": review["machine_accepted"] / label["examples"],
        "label_manifest_sha256": hashlib.sha256(
            (output / "labels/label-manifest.json").read_bytes()
        ).hexdigest(),
        "review_manifest_sha256": hashlib.sha256(
            (output / "review/review-manifest.json").read_bytes()
        ).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pilot-seeds", type=int, default=4)
    parser.add_argument("--full-seeds", type=int, default=32)
    parser.add_argument("--teacher-model", default="deepseek-flash")
    parser.add_argument("--review-model", default="deepseek-v4-pro")
    parser.add_argument("--native-only", action="store_true")
    parser.add_argument("--min-structural-fraction", type=float, default=0.90)
    parser.add_argument("--min-review-fraction", type=float, default=0.70)
    args = parser.parse_args()
    if not 1 <= args.pilot_seeds <= args.full_seeds <= 32:
        raise ValueError("Source limits exceed the bounded corpus job")
    if not (
        0 <= args.min_structural_fraction <= 1 and 0 <= args.min_review_fraction <= 1
    ):
        raise ValueError("Invalid pilot gate fractions")
    args.output.mkdir(parents=True, exist_ok=False)
    source_rows = [
        json.loads(line) for line in args.seeds.read_text().splitlines() if line
    ]
    cohort, selection = compose_cohort(source_rows)
    cohort_path = args.output / "cohort-seeds.jsonl"
    cohort_path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in cohort)
    )
    (args.output / "cohort-selection.json").write_text(
        json.dumps(selection, ensure_ascii=False, indent=2)
    )
    if args.native_only:
        print(json.dumps(native_preflight(cohort, args.output)), flush=True)
        return
    state = {
        "schema": "magi.blueprint-construction-job.v2",
        "started_at": datetime.now(UTC).isoformat(),
        "source_seeds_sha256": hashlib.sha256(args.seeds.read_bytes()).hexdigest(),
        "cohort_sha256": hashlib.sha256(cohort_path.read_bytes()).hexdigest(),
        "cohort_sources": len(cohort),
        "pilot_seeds": args.pilot_seeds,
        "full_seeds": args.full_seeds,
        "scenarios": list(SCENARIOS),
        "languages": ["vi", "en"],
        "min_structural_fraction": args.min_structural_fraction,
        "min_review_fraction": args.min_review_fraction,
        "max_logical_label_calls": (args.pilot_seeds + args.full_seeds)
        * len(SCENARIOS)
        * 2,
        "max_logical_review_calls": (args.pilot_seeds + args.full_seeds)
        * len(SCENARIOS)
        * 2,
        "max_http_attempts_per_logical_call": 3,
        "training_started": False,
        "benchmark_started": False,
        "training_ready": False,
        "teacher_model": args.teacher_model,
        "review_model": args.review_model,
    }
    with (args.output / "construction-plan.json").open("x") as stream:
        json.dump(state, stream, ensure_ascii=False, indent=2)
    state["pilot"] = run_batch(
        cohort_path,
        args.output / "pilot",
        args.pilot_seeds,
        args.pilot_seeds * len(SCENARIOS) * 2,
        args.teacher_model,
        args.review_model,
    )
    pilot = state["pilot"]
    if (
        pilot["structural_fraction"] < args.min_structural_fraction
        or pilot["machine_acceptance_fraction"] < args.min_review_fraction
    ):
        state["status"] = "PILOT_REJECTED_NO_FULL_CORPUS_CALLS"
    else:
        print(json.dumps({"event": "pilot_gate_passed", **pilot}), flush=True)
        state["full"] = run_batch(
            cohort_path,
            args.output / "corpus",
            args.full_seeds,
            args.full_seeds * len(SCENARIOS) * 2,
            args.teacher_model,
            args.review_model,
        )
        state["status"] = "CORPUS_CANDIDATES_READY_FOR_FINAL_DATASET_AUDIT"
    phase = "corpus" if "full" in state else "pilot"
    try:
        state["automated_dataset_audit"] = audit_corpus(
            args.output / phase / "review/reviewed-examples.jsonl",
            cohort_path,
            args.output / phase / "audit",
        )
    except Exception as error:  # noqa: BLE001 - preserve construction evidence for final review.
        state["audit_error"] = str(error)
        state["audit_status"] = "FAILED_REQUIRES_REVIEW"
    state["finished_at"] = datetime.now(UTC).isoformat()
    with (args.output / "construction-result.json").open("x") as stream:
        json.dump(state, stream, ensure_ascii=False, indent=2)
    print(json.dumps(state), flush=True)


if __name__ == "__main__":
    main()
