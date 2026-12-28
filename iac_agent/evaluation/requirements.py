"""Independent canonical requirements grading, with no model or tool calls."""

import argparse
import fnmatch
import hashlib
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..requirements.contract import FIELDS, validate_spec


def facts(spec: dict) -> dict[str, Any]:
    """Flatten only asserted facts; proposals and unknowns are not user facts."""
    result = {"services." + name: True for name in spec.get("services", [])}
    if spec.get("region") is not None:
        result["region"] = spec["region"]
    for section in FIELDS:
        result.update(
            {section + "." + key: value for key, value in spec.get(section, {}).items()}
        )
    return result


def _normalized(value: Any) -> str:
    if type(value) in (int, float) and math.isfinite(value):
        return "number:" + format(value, ".12g")
    if isinstance(value, list):
        return json.dumps(
            sorted(_normalized(item) for item in value), ensure_ascii=False
        )
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _prf(true_positives: int, predicted: int, expected: int) -> dict[str, float]:
    precision = true_positives / predicted if predicted else float(expected == 0)
    recall = true_positives / expected if expected else 1.0
    return {
        "precision": precision,
        "recall": recall,
        "f1": 2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0,
    }


def grade(case: dict, output: Any) -> dict:
    """Score against independent gold; unsupported facts never become defaults."""
    try:
        validate_spec(output)
    except (ValueError, TypeError) as error:
        return {
            "schema_validity": 0.0,
            "schema_error": str(error)[:2000],
            "field_precision": 0.0,
            "field_recall": 0.0,
            "field_f1": 0.0,
            "hallucinated_assumption_rate": None,
            "clarification_f1": 0.0 if case.get("evaluate_questions", True) else None,
            "conflict_f1": 0.0 if case.get("evaluate_conflicts", True) else None,
            "evidence_coverage": 0.0,
            "passed": False,
        }
    expected, predicted = facts(case["gold_spec"]), facts(output)
    unscored = []
    if case.get("scored_fields"):

        def included(key):
            return any(
                fnmatch.fnmatchcase(key, pattern) for pattern in case["scored_fields"]
            )

        expected = {key: value for key, value in expected.items() if included(key)}
        unscored = sorted(key for key in predicted if not included(key))
        predicted = {key: value for key, value in predicted.items() if included(key)}
        for service in case.get("optional_services", []):
            key = "services." + service
            if key not in expected and key in predicted:
                predicted.pop(key)
                unscored.append(key)
        for key in case.get("case_insensitive_fields", []):
            for mapping in (expected, predicted):
                if isinstance(mapping.get(key), str):
                    mapping[key] = mapping[key].casefold()
    correct = {
        key
        for key in expected
        if key in predicted
        and _normalized(expected[key]) == _normalized(predicted[key])
    }
    unsupported = {key for key in predicted if key not in correct}
    score = _prf(len(correct), len(predicted), len(expected))
    required_questions = set(case["required_questions"])
    asked = {row["field"] for row in output["questions"]}
    questions = _prf(
        len(asked & required_questions), len(asked), len(required_questions)
    )
    conflicts = {
        (row["field"], _normalized(row["values"])) for row in output["conflicts"]
    }
    expected_conflicts = {
        (row["field"], _normalized(row["values"]))
        for row in case["gold_spec"]["conflicts"]
    }
    conflict_score = _prf(
        len(conflicts & expected_conflicts), len(conflicts), len(expected_conflicts)
    )
    visible = [
        case["user_prompt"],
        *[row["text"] for row in case.get("history", []) if row["role"] == "user"],
    ]
    supported_quotes = {
        key
        for key, quotes in output["evidence"].items()
        if quotes and all(any(quote in text for text in visible) for quote in quotes)
    }
    conflict_evidence = [
        row
        for row in output["conflicts"]
        if row["evidence"]
        and all(any(quote in text for text in visible) for quote in row["evidence"])
    ]
    conflict_grounding = (
        len(conflict_evidence) / len(output["conflicts"])
        if output["conflicts"]
        else 1.0
    )
    evidence = (
        len(correct & supported_quotes) / len(correct)
        if correct
        else float(not expected)
    )
    allowed = {
        (row["field"], _normalized(row["value"])) for row in case["valid_assumptions"]
    }
    assumptions = output["assumptions"]
    valid_assumptions = sum(
        (row["field"], _normalized(row["value"])) in allowed for row in assumptions
    )
    assumed_precision = valid_assumptions / len(assumptions) if assumptions else 1.0
    result = {
        "schema_validity": 1.0,
        **{"field_" + key: value for key, value in score.items()},
        "hallucinated_assumption_rate": len(unsupported) / len(predicted)
        if predicted
        else 0.0,
        "clarification_precision": questions["precision"],
        "clarification_recall": questions["recall"],
        "clarification_f1": questions["f1"],
        "conflict_f1": conflict_score["f1"],
        "evidence_coverage": evidence,
        "conflict_evidence_coverage": conflict_grounding,
        "marked_assumption_precision": assumed_precision,
        "missing_fields": sorted(set(expected) - correct),
        "unsupported_fields": sorted(unsupported),
        "unnecessary_questions": sorted(asked - required_questions),
        "missing_questions": sorted(required_questions - asked),
    }
    result["unscored_fields"] = sorted(unscored)
    if not case.get("evaluate_questions", True):
        for key in (
            "clarification_precision",
            "clarification_recall",
            "clarification_f1",
        ):
            result[key] = None
    if not case.get("evaluate_conflicts", True):
        result["conflict_f1"] = None
    if not case.get("evaluate_assumptions", True):
        result["marked_assumption_precision"] = None
    result["passed"] = (
        score["f1"] == 1.0
        and evidence == 1.0
        and (not case.get("evaluate_questions", True) or questions["f1"] == 1.0)
        and (
            not case.get("evaluate_conflicts", True)
            or (conflict_score["f1"] == 1.0 and conflict_grounding == 1.0)
        )
        and (not case.get("evaluate_assumptions", True) or assumed_precision == 1.0)
    )
    return result


def load_cases(path: Path) -> list[dict]:
    """Validate a frozen dataset, including gold shape and unique identifiers."""
    data = json.loads(path.read_text())
    cases = data["cases"] if isinstance(data, dict) else data
    if not isinstance(cases, list) or not cases:
        raise ValueError("Dataset must contain cases")
    identifiers = []
    for case in cases:
        required = {
            "id",
            "level",
            "user_prompt",
            "gold_spec",
            "required_questions",
            "valid_assumptions",
        }
        if not required <= case.keys() or case["level"] not in {
            "clear",
            "ambiguous",
            "conflicting_or_missing",
        }:
            raise ValueError("Invalid case metadata")
        if not isinstance(case["user_prompt"], str) or not case["user_prompt"].strip():
            raise ValueError("Empty user prompt")
        validate_spec(case["gold_spec"])
        identifiers.append(case["id"])
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("Duplicate case IDs")
    return cases


def dataset_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def select_cases(cases: list[dict], limit: int | None = None) -> list[dict]:
    """Use a fixed interleaved screen across the three difficulty groups."""
    if limit is None:
        return cases
    if not 1 <= limit <= len(cases):
        raise ValueError("Screen size must be within the dataset")
    groups = [
        [case for case in cases if case["level"] == level]
        for level in ("clear", "ambiguous", "conflicting_or_missing")
    ]
    return [
        group[index]
        for index in range(max(map(len, groups)))
        for group in groups
        if index < len(group)
    ][:limit]


def aggregate(
    cases: list[dict], predictions: list[dict], repeats: int = 3
) -> tuple[dict, list[dict]]:
    """Summarize independent replicate macro means; missing trials stay incomplete."""
    lookup = {case["id"]: case for case in cases}
    seen, groups, graded = set(), defaultdict(list), []
    for prediction in predictions:
        case_id, model, method, repeat = (
            prediction[key] for key in ("case_id", "model", "method", "repeat")
        )
        key = (model, method, case_id, repeat)
        if (
            key in seen
            or case_id not in lookup
            or type(repeat) is not int
            or not 0 <= repeat < repeats
        ):
            raise ValueError("Duplicate, unexpected or invalid trial")
        seen.add(key)
        metrics = grade(lookup[case_id], prediction.get("output"))
        for name in (
            "elapsed_seconds",
            "input_tokens",
            "output_tokens",
            "cost_usd",
            "rate_limit_errors",
            "model_calls",
        ):
            metrics[name] = prediction.get(name)
        row = {
            "case_id": case_id,
            "model": model,
            "method": method,
            "repeat": repeat,
            "level": lookup[case_id]["level"],
            "metrics": metrics,
            "downstream": prediction.get(
                "downstream",
                {
                    "status": "NOT_RUN",
                    "reason": "Stage-only evaluation does not execute Terraform, scanners or LocalStack.",
                },
            ),
        }
        graded.append(row)
        groups[(model, method)].append(row)
    summaries = []
    for (model, method), rows in sorted(groups.items()):
        numeric = {
            key
            for row in rows
            for key, value in row["metrics"].items()
            if type(value) in (bool, int, float)
        }
        summary = {
            "model": model,
            "method": method,
            "trials": len(rows),
            "expected_trials": len(cases) * repeats,
            "complete": len(rows) == len(cases) * repeats,
            "metrics": {},
            "by_level": {},
        }
        for metric in sorted(numeric):
            valid = [
                float(row["metrics"][metric])
                for row in rows
                if type(row["metrics"].get(metric)) in (bool, int, float)
            ]
            replicate_means = []
            for repeat in range(repeats):
                values = [
                    float(row["metrics"][metric])
                    for row in rows
                    if row["repeat"] == repeat
                    and type(row["metrics"].get(metric)) in (bool, int, float)
                ]
                if values:
                    replicate_means.append(statistics.mean(values))
            summary["metrics"][metric] = {
                "mean": statistics.mean(replicate_means),
                "std": statistics.stdev(replicate_means)
                if len(replicate_means) > 1
                else None,
                "replicate_means": replicate_means,
                "valid_trials": len(valid),
                "trial_std": statistics.pstdev(valid) if valid else None,
            }
        for level in sorted({case["level"] for case in cases}):
            selected = [row for row in rows if row["level"] == level]
            summary["by_level"][level] = {
                "trials": len(selected),
                "passed": sum(row["metrics"]["passed"] for row in selected),
                "field_f1": statistics.mean(
                    row["metrics"]["field_f1"] for row in selected
                )
                if selected
                else None,
            }
        summaries.append(summary)
    return {
        "schema": "magi.requirements-report.v1",
        "cases": len(cases),
        "repeats": repeats,
        "complete": bool(summaries) and all(row["complete"] for row in summaries),
        "uncertainty": "mean and sample std of replicate macro means; trial_std includes case heterogeneity",
        "hallucination_denominator": "schema-valid outputs only; invalid outputs are scored separately",
        "configurations": summaries,
    }, graded


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cases", type=Path, default=Path("eval/requirements/cases.json")
    )
    parser.add_argument("--check-dataset", action="store_true")
    parser.add_argument("--predictions", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    cases = select_cases(load_cases(args.cases), args.limit)
    if args.check_dataset:
        print(
            json.dumps(
                {
                    "cases": len(cases),
                    "dataset_sha256": dataset_hash(args.cases),
                    "gold_sanity": all(
                        grade(case, case["gold_spec"])["passed"] for case in cases
                    ),
                    "model_evaluation": False,
                }
            )
        )
        return
    if not args.predictions or not args.output or args.repeats < 3:
        parser.error(
            "--predictions, --output and at least three repeats are required for comparison"
        )
    predictions = [
        json.loads(line)
        for line in args.predictions.read_text().splitlines()
        if line.strip()
    ]
    summary, graded = aggregate(cases, predictions, args.repeats)
    summary.update(
        dataset_sha256=dataset_hash(args.cases),
        predictions_sha256=dataset_hash(args.predictions),
    )
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    )
    (args.output / "grades.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in graded)
    )
    print(
        json.dumps(
            {
                "complete": summary["complete"],
                "configurations": len(summary["configurations"]),
                "output": str(args.output),
            }
        )
    )


if __name__ == "__main__":
    main()
