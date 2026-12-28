"""Regrade frozen IaCGen calls and export report evidence/figures without APIs."""

import argparse
import csv
import hashlib
import json
import statistics
from pathlib import Path

from iac_agent.evaluation.requirements import aggregate, dataset_hash, load_cases

PREFIX = "2026-12-18-iacgen-"
FULL = (
    ("flash-structured", "Flash: zero-shot"),
    ("flash-format_instruction", "Flash: mapping"),
    ("flash-fewshot_format", "Flash: mapping + examples"),
    ("pro-fewshot_format", "Pro: mapping + examples"),
)
MODEL_SCREEN = ("qwen-fewshot", "flash-fewshot", "pro-fewshot")


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def cost_bounds(rows: list[dict]) -> dict | None:
    """Keep absent billing data unknown, including unpriced Kaggle GPU time."""
    costs = []
    for row in rows:
        calls = row.get("calls", [])
        bounds = [call.get("estimated_cost_usd_bounds") for call in calls]
        if not bounds or not all(bounds):
            return None
        costs.append(
            {key: sum(item[key] for item in bounds) for key in ("low", "high")}
        )
    return {
        key: statistics.mean(item[key] for item in costs) * 1000
        for key in ("low", "high")
    }


def describe(cases: list[dict], rows: list[dict]) -> tuple[dict, list[dict]]:
    summary, grades = aggregate(cases, rows, repeats=3)
    if not summary["complete"] or len(summary["configurations"]) != 1:
        raise ValueError("Each report entry needs one complete three-replicate run")
    result = summary["configurations"][0]
    result["estimated_usd_per_1000_requests_bounds"] = cost_bounds(rows)
    result["schema_valid_trials"] = sum(g["metrics"]["schema_validity"] for g in grades)
    result["exact_scoped_pass_trials"] = sum(g["metrics"]["passed"] for g in grades)
    result["total_model_calls"] = sum(row["model_calls"] for row in rows)
    result["total_rate_limit_errors"] = sum(
        row.get("rate_limit_errors", 0) for row in rows
    )
    result["fresh_api_calls"] = (
        sum(row["fresh_api_calls"] for row in rows)
        if all("fresh_api_calls" in row for row in rows)
        else None
    )
    return result, grades


def message_hashes(rows: list[dict]) -> dict[str, str]:
    return {
        row["case_id"]: hashlib.sha256(
            json.dumps(
                row["calls"][0]["messages"], ensure_ascii=False, sort_keys=True
            ).encode()
        ).hexdigest()
        for row in rows
        if row["repeat"] == 0
    }


def build_evidence(root: Path) -> dict:
    dataset = root / "eval/requirements/iacgen-native-v1/cases.json"
    plan_path = dataset.with_name("experiment-plan.json")
    plan = json.loads(plan_path.read_text())
    if dataset_hash(dataset) != plan["dataset_sha256"]:
        raise ValueError("Dataset differs from frozen experiment plan")
    cases = load_cases(dataset)
    ids = {case["id"] for case in cases}
    screen_ids = set(plan["screen_case_ids"])
    validation_ids = set(plan["validation_case_ids"])
    if screen_ids & validation_ids or screen_ids | validation_ids != ids:
        raise ValueError("Screen and validation must partition the frozen dataset")
    screen = [case for case in cases if case["id"] in screen_ids]
    validation = [case for case in cases if case["id"] in validation_ids]
    evidence = {
        "schema": "magi.iacgen-evidence.v1",
        "dataset_sha256": dataset_hash(dataset),
        "experiment_plan_sha256": dataset_hash(plan_path),
        "case_counts": {
            "all": len(cases),
            "screen": len(screen),
            "validation": len(validation),
        },
        "repeats": 3,
        "uncertainty": "Mean +/- sample SD of three replicate macro means, not a confidence interval.",
        "cost_note": "Observed usage times published price bounds, USD per 1000 requests; unknown for unpriced runs. Not an invoice.",
        "screen": {},
        "full": {},
        "provenance": {},
    }
    comparisons = {}
    for path in sorted(
        (root / "eval/results").glob(PREFIX + "screen-*/predictions.jsonl")
    ):
        name = path.parent.name.removeprefix(PREFIX + "screen-").removesuffix("-v1")
        rows = read_jsonl(path)
        result, _ = describe(screen, rows)
        result["raw_directory"] = str(path.parent.relative_to(root))
        result["legacy_projection_diagnostic_only"] = name.endswith("baseline")
        result["late_supplementary_screen"] = name in {
            "flash-gap_clarification",
            "flash-decomposed",
            "flash-self_consistency",
            "mixed-reflection",
        }
        evidence["screen"][name] = result
        evidence["provenance"][str(path.relative_to(root))] = dataset_hash(path)
        if name in MODEL_SCREEN:
            comparisons[name] = message_hashes(rows)
        manifest = path.with_name("manifest.json")
        if manifest.exists():
            metadata = json.loads(manifest.read_text())
            if metadata["dataset_sha256"] != plan["dataset_sha256"]:
                raise ValueError("Run dataset hash differs from frozen plan")
            result["manifest"] = metadata
            evidence["provenance"][str(manifest.relative_to(root))] = dataset_hash(
                manifest
            )
    if set(comparisons) != set(MODEL_SCREEN):
        raise ValueError("Missing matched model screen")
    if not all(comparisons[MODEL_SCREEN[0]] == value for value in comparisons.values()):
        raise ValueError("The three-model screen did not receive identical messages")
    evidence["matched_fewshot_screen_message_hashes"] = comparisons[MODEL_SCREEN[0]]
    for name, label in FULL:
        path = root / "eval/results" / f"{PREFIX}full-{name}-v1/predictions.jsonl"
        rows = read_jsonl(path)
        result, _ = describe(cases, rows)
        selected = [row for row in rows if row["case_id"] in validation_ids]
        result["validation"], grades = describe(validation, selected)
        result["validation_failures"] = [
            row for row in grades if not row["metrics"]["passed"]
        ]
        result["label"] = label
        result["raw_directory"] = str(path.parent.relative_to(root))
        manifest = path.with_name("manifest.json")
        result["manifest"] = json.loads(manifest.read_text())
        if result["manifest"]["dataset_sha256"] != plan["dataset_sha256"]:
            raise ValueError("Full run dataset hash differs from frozen plan")
        evidence["full"][name] = result
        for source in (path, manifest):
            evidence["provenance"][str(source.relative_to(root))] = dataset_hash(source)
    evidence["eligible_validation_configurations"] = [
        name
        for name, run in evidence["full"].items()
        if run["validation"]["metrics"]["schema_validity"]["mean"] == 1.0
        and run["validation"]["metrics"]["evidence_coverage"]["mean"] >= 0.95
    ]
    environment = (
        root
        / ".iac-agent/kaggle-iacgen-qwen-fewshot-20261218/results/shard-00/environment.json"
    )
    evidence["qwen_environment"] = json.loads(environment.read_text())
    evidence["provenance"][str(environment.relative_to(root))] = dataset_hash(
        environment
    )
    return evidence


def export_csv(evidence: dict, path: Path) -> None:
    columns = [
        "split",
        "configuration",
        "model",
        "method",
        "trials",
        "metric",
        "mean",
        "std",
        "valid_trials",
    ]
    with path.open("x", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for split, configurations in (
            ("screen10", evidence["screen"]),
            ("all30", evidence["full"]),
            (
                "validation20",
                {key: run["validation"] for key, run in evidence["full"].items()},
            ),
        ):
            for name, configuration in configurations.items():
                for metric, values in configuration["metrics"].items():
                    writer.writerow(
                        {
                            "split": split,
                            "configuration": name,
                            **{
                                key: configuration[key]
                                for key in ("model", "method", "trials")
                            },
                            "metric": metric,
                            **{
                                key: values[key]
                                for key in ("mean", "std", "valid_trials")
                            },
                        }
                    )


def plot(evidence: dict, destination: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update(
        {"font.size": 11, "axes.spines.top": False, "axes.spines.right": False}
    )
    values = [
        evidence["full"][name]["validation"]["metrics"]["field_f1"] for name, _ in FULL
    ]
    figure, axes = plt.subplots(figsize=(10.2, 5.2), layout="constrained")
    bars = axes.bar(
        range(4),
        [row["mean"] for row in values],
        yerr=[row["std"] for row in values],
        capsize=5,
        color=["#94a3b8", "#60a5fa", "#0d9488", "#818cf8"],
    )
    axes.set(
        xticks=range(4),
        xticklabels=[label.replace(": ", ":\n") for _, label in FULL],
        ylim=(0, 1.09),
        ylabel="Scoped field F1",
        title="IaCGen: 20 validation cases x 3 independent replicates",
    )
    axes.bar_label(bars, labels=[f"{row['mean']:.3f}" for row in values], padding=7)
    axes.text(
        0.01,
        0.97,
        "Error bars: sample SD of replicate macro means",
        transform=axes.transAxes,
        fontsize=9,
        va="top",
    )
    for extension in ("png", "pdf"):
        figure.savefig(destination / f"iacgen-validation-v1.{extension}", dpi=180)
    plt.close(figure)
    figure, axes = plt.subplots(1, 2, figsize=(10.4, 4.5), layout="constrained")
    names = ["Qwen 2.5 3B", "DeepSeek Flash", "DeepSeek Pro"]
    for axis, metric, title in zip(
        axes,
        ("field_f1", "schema_validity"),
        ("Scoped field F1", "Schema-valid fraction"),
        strict=True,
    ):
        values = [evidence["screen"][name]["metrics"][metric] for name in MODEL_SCREEN]
        bars = axis.bar(
            range(3),
            [row["mean"] for row in values],
            yerr=[row["std"] for row in values],
            capsize=4,
            color=["#94a3b8", "#0d9488", "#818cf8"],
        )
        axis.set(xticks=range(3), xticklabels=names, ylim=(0, 1.12), title=title)
        axis.tick_params(axis="x", labelsize=9)
        axis.bar_label(bars, labels=[f"{row['mean']:.3f}" for row in values], padding=7)
    figure.suptitle(
        "IaCGen screen: same v1 few-shot messages, 10 cases x 3 replicates\nQwen: unconstrained greedy JSON; cloud: JSON-object mode",
        fontsize=12,
    )
    for extension in ("png", "pdf"):
        figure.savefig(destination / f"iacgen-model-screen-v1.{extension}", dpi=180)
    plt.close(figure)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New evidence directory; never overwrites raw results",
    )
    args = parser.parse_args()
    evidence = build_evidence(args.root)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n"
    )
    export_csv(evidence, args.output / "metrics.csv")
    plot(evidence, args.output)
    print(
        json.dumps(
            {
                "complete": True,
                "output": str(args.output),
                "full_configurations": len(evidence["full"]),
                "screen_configurations": len(evidence["screen"]),
            }
        )
    )


if __name__ == "__main__":
    main()
