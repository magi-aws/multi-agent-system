"""Use separate Kaggle GPUs for disjoint case shards and produce one output ZIP."""
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter
import zipfile


def runner_module(data):
    spec = importlib.util.spec_from_file_location("pilot_runner", data / "run.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    return runner


def merge(data, output, modes, shards, elapsed):
    runner = runner_module(data)
    manifest = runner.verify_inputs(data)
    expected_ids = set(manifest["selected_ids"])
    environments, reports = [], []
    for index in range(shards):
        environments.append(json.loads((output / f"shard-{index:02}/environment.json").read_text()))
    for mode in modes:
        cases, calls = [], []
        for index in range(shards):
            folder = output / f"shard-{index:02}"
            cases.extend(json.loads((folder / (mode + ".json")).read_text())["cases"])
            calls.extend({**row, "shard": index} for line in (folder / "model-calls.jsonl").read_text().splitlines()
                         if (row := json.loads(line))["mode"] == mode)
        identifiers = [row["id"] for row in cases]
        if len(set(identifiers)) != len(identifiers) or set(identifiers) - expected_ids:
            raise ValueError("Shard outputs contain duplicate or unexpected cases.")
        cases.sort(key=lambda row: row["id"])
        report = runner.summarize(mode, cases, calls, len(expected_ids))
        report["false_success_ids"] = [row["id"] for row in cases if row["status"] == "SUCCEEDED" and not row["passed"]]
        report["case_wall_seconds_sum"] = round(sum(row["elapsed_ms"] for row in cases) / 1000, 3)
        runner.save_json(output / (mode + ".json"), report)
        reports.append(report)
    comparison = {"environment": environments, "elapsed_seconds": round(elapsed, 3),
        "modes": [{key: value for key, value in report.items() if key != "cases"} for report in reports],
        "complete": all(report["complete"] for report in reports), "shards": shards,
        "experiment_id": environments[0]["experiment_id"]}
    runner.save_json(output / "comparison.json", comparison)
    return comparison


def run_variant(args, data, output, intake_model, label):
    output.mkdir()
    processes = []
    started = perf_counter()
    try:
        for index in range(args.shards):
            command = [sys.executable, str(data / "run.py"), "--input", str(data),
                "--output", str(output / f"shard-{index:02}"), "--model", args.model,
                "--device-index", str(index), "--shard-index", str(index), "--shard-count", str(args.shards),
                "--max-seconds", str(args.max_seconds), "--experiment-id", args.experiment_id + "-" + label,
                "--modes", *args.modes, '--harnesses', *args.harnesses]
            if args.revision:
                command += ["--revision", args.revision]
            if intake_model:
                command += ["--intake-model", intake_model]
            if intake_model and args.intake_revision:
                command += ["--intake-revision", args.intake_revision]
            if args.trace_recording:
                command.append("--trace-recording")
            if args.trace_stream:
                command.append("--trace-stream")
            processes.append(subprocess.Popen(command))
        codes = [process.wait() for process in processes]
        if any(codes):
            raise RuntimeError(f"Kaggle {label} worker failure: exit codes {codes}")
        sys.path.insert(0, str(data))
        from harness import report_modes
        labels = [name for name, _, _ in report_modes(args.modes, args.harnesses)]
        report = merge(data, output, labels, args.shards, perf_counter() - started)
        if not report["complete"]:
            raise RuntimeError(f"The time budget ended before all {label} cases completed.")
        report["case_results"] = {mode: json.loads((output / (mode + ".json")).read_text())["cases"]
                                  for mode in labels}
        return report
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=30)


def routing_comparison(control, routed):
    baseline = {row["mode"]: row for row in control["modes"]}
    candidate = {row["mode"]: row for row in routed["modes"]}
    paired = {}
    for mode in sorted(set(baseline) & set(candidate)):
        left = {row["id"]: row for row in control["case_results"][mode]}
        right = {row["id"]: row for row in routed["case_results"][mode]}
        shared = sorted(set(left) & set(right))
        changed = [{"id": identifier, "control_passed": left[identifier]["passed"],
                    "routed_passed": right[identifier]["passed"],
                    "control_status": left[identifier]["status"], "routed_status": right[identifier]["status"]}
                   for identifier in shared if left[identifier]["passed"] != right[identifier]["passed"]]
        paired[mode] = {"matched_cases": len(shared), "changed_pass_results": changed,
            "control_pass_rate": sum(left[key]["passed"] for key in shared) / len(shared) if shared else None,
            "routed_pass_rate": sum(right[key]["passed"] for key in shared) / len(shared) if shared else None,
            "control_model_calls": baseline[mode]["model_calls"],
            "routed_model_calls": candidate[mode]["model_calls"],
            "control_model_usage": baseline[mode]["model_usage"],
            "routed_model_usage": candidate[mode]["model_usage"]}
    return {"schema": "magi.model-routing-comparison.v1", "paired": paired,
            "control": {"environment": control["environment"], "elapsed_seconds": control["elapsed_seconds"]},
            "routed": {"environment": routed["environment"], "elapsed_seconds": routed["elapsed_seconds"]},
            "aws_deployment_tested": False}


def main():
    # runpy.run_path (used by Kaggle) does not add this directory to sys.path.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--revision")
    parser.add_argument("--intake-model")
    parser.add_argument("--intake-revision")
    parser.add_argument("--shards", type=int, default=2)
    parser.add_argument("--max-seconds", type=int, default=7200)
    parser.add_argument("--modes", nargs="+", choices=("full", "catalog_fast"), default=["full"])
    parser.add_argument("--experiment-id", required=True)
    parser.add_argument("--trace-recording", action="store_true")
    parser.add_argument("--trace-stream", action="store_true")
    from harness import VARIANTS
    parser.add_argument('--harnesses', nargs='+', choices=VARIANTS, default=['baseline'])
    args = parser.parse_args()
    import torch
    if not 1 <= args.shards <= torch.cuda.device_count():
        raise RuntimeError("The notebook did not receive enough CUDA GPUs for the requested shards.")
    args.output.mkdir(parents=True, exist_ok=False)
    try:
        if args.intake_model:
            control = run_variant(args, args.input, args.output / "control", None, "all-large")
            routed = run_variant(args, args.input, args.output / "routed", args.intake_model, "small-intake")
            comparison = routing_comparison(control, routed)
            runner = runner_module(args.input)
            runner.save_json(args.output / "routing-comparison.json", comparison)
            print(json.dumps({"event": "routing_comparison", **comparison}, indent=2), flush=True)
        else:
            report = run_variant(args, args.input, args.output, None, "control")
            print(json.dumps({"event": "all_shards_finished", **report}, indent=2), flush=True)
    finally:
        archive_path = args.output.with_suffix(".zip")
        with zipfile.ZipFile(archive_path, "x", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(args.output.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(args.output.parent).as_posix())
        print(json.dumps({"event": "output_archive", "path": str(archive_path), "bytes": archive_path.stat().st_size}), flush=True)


if __name__ == "__main__":
    main()
