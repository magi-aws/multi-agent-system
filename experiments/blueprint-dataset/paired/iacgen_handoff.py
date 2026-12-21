"""Seal the evaluation-only I01 snapshot, screening and controller findings."""

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import yaml
from d01_packet import seal
from iacgen_exclusion import read, lines, save, table, verify_manifest


def diagnoses(snapshot):
    records = {r["id"]: r for r in lines(snapshot / "benchmark-records.jsonl")}
    with (snapshot / "analysis/parse-failures.csv").open(encoding="utf-8-sig") as handle:
        failures = list(csv.DictReader(handle))
    result = []
    for failure in failures:
        if failure["cohort"] != "iacgen":
            raise ValueError("Unexpected local parser failure")
        record = records[failure["id"]]
        code = (snapshot / "source" / record["path"]).read_bytes().decode()
        finding = dict(id=record["id"], path=record["path"], error=failure["error"], sha256=failure["sha256"],
            template_changed=False, valid_reference_claimed=False, duplicate_keys=[])
        try:
            node = yaml.compose(code, Loader=yaml.SafeLoader)
            seen = set()

            def visit(item, path):
                if id(item) in seen:
                    return
                seen.add(id(item))
                if isinstance(item, yaml.MappingNode):
                    keys = defaultdict(list)
                    for key, value in item.value:
                        keys[str(key.value)].append(key.start_mark.line + 1)
                        visit(value, path + "/" + str(key.value))
                    for key, positions in keys.items():
                        if len(positions) > 1:
                            finding["duplicate_keys"].append(dict(path=path + "/" + key, lines=positions))
                elif isinstance(item, yaml.SequenceNode):
                    for position, value in enumerate(item.value):
                        visit(value, path + "/" + str(position))

            visit(node, "")
            if not finding["duplicate_keys"] or finding["error"] != "DuplicateKey":
                raise ValueError("Failure diagnosis not reproduced")
        except yaml.YAMLError as error:
            mark = getattr(error, "problem_mark", None)
            if type(error).__name__ != finding["error"] or mark is None:
                raise ValueError("Parser diagnosis differs") from error
            finding.update(problem=error.problem, line=mark.line + 1,
                preceding_source_line=code.splitlines()[max(0, mark.line - 1)])
        result.append(finding)
    if len(result) != 7:
        raise ValueError("Unexpected I01 failure scope")
    return result


def run(args):
    snapshot = args.snapshot
    result = read(snapshot / "snapshot-result.json")
    verify_manifest(snapshot, "snapshot-manifest.json", result["source_manifest_sha256"])
    verify_manifest(snapshot / "analysis", "content-manifest.json")
    analysis = read(snapshot / "analysis/report.json")
    root = args.output
    root.mkdir(parents=True, exist_ok=False)
    members = set(read(snapshot / "snapshot-manifest.json")) | {"snapshot-manifest.json", "snapshot-result.json", "upstream-main.json"}
    members.update("analysis/" + name for name in read(snapshot / "analysis/content-manifest.json"))
    members.add("analysis/content-manifest.json")
    for name in sorted(members):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(snapshot / name, target)
    review = root / "controller-review"
    review.mkdir()
    save(review / "parse-diagnoses.json", diagnoses(snapshot))
    with (args.publication / "index.csv").open(encoding="utf-8-sig") as handle:
        published = list(csv.DictReader(handle))
    coverage = Counter((r["format"], r["ready"], r["scenario"]) for r in published)
    table(review / "format-readiness-coverage.csv", [dict(format=k[0], ready=k[1], scenario=k[2], count=v)
        for k, v in sorted(coverage.items())], ["format", "ready", "scenario", "count"])
    save(review / "augmentation-gaps.json", dict(published_ids=len(published),
        cloudformation_blocked_create_modify=sum(r["format"] == "cloudformation" and r["ready"] == "False" and r["scenario"] != "inspect" for r in published),
        existing_raw_pilot=dict(blocked_terraform=16, ready_cloudformation=16, reviewed=False),
        recommendation="After reviewing the existing 32, add meaningful CloudFormation clarification/conflict/proposal/correction cases and complete Terraform follow-up/code cases. Stay within the 96-candidate cap and preserve all parent holds. Balance format and readiness; translations/descendants add no independent groups.",
        training_ready=False))
    source = Path(__file__).resolve().parent
    for name in ("iacgen_snapshot.py", "iacgen_exclusion.py", "iacgen_handoff.py", "test_iacgen_exclusion.py"):
        destination = root / "review-scripts" / name
        destination.parent.mkdir(exist_ok=True)
        shutil.copyfile(source / name, destination)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    save(root / "metadata-controller.json", dict(source_commit=commit, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        analysis_sha256=hashlib.sha256((snapshot / "analysis/report.json").read_bytes()).hexdigest(),
        published_case_ids=232, draft_case_ids=32, benchmark_rows=153, benchmark_parsed=146,
        benchmark_parser_failures=7, lead_pairs=348, new_exact_lineage_exclusions=0,
        full_goal_complete=False, accepted=0, training_ready=False, formal_benchmark_allowed=False))
    (root / "README.md").write_text("""# I01: evaluation-only IaCGen exclusion evidence

This is exclusion evidence, NOT training data and NOT new candidate examples.
Do not concatenate its JSONL/source files into training or student prompts.
The candidate corpus remains 232 published IDs; the 32 raw pilot drafts are separate.

The pinned Tianyi2/IaCGen revision is f2c609a104e4d2d81fd55c8a81d3510dfd5a65fb.
All 153 original prompts and reference template byte hashes were retained and
compared with the existing app evaluation snapshot. The app importer had trimmed
outer whitespace in 79 prompts; this snapshot retains the untouched CSV prompts.
Source LICENSE and README are included. Repository: https://github.com/Tianyi2/IaCGen .
No upstream code, application payload, model inference or AWS operation was run.

All 153 benchmark cases were compared with 570 local entries: 306 code entries
(sources, actual attachments and targets) plus 264 request-only entries. Coverage
includes all 78 bank sources, the 232 published IDs and 32 unreviewed pilot IDs.
146 benchmark templates parsed with strict duplicate-key checks; seven did not.
The seven still received raw/token comparisons. Their exact syntax/duplicate-key
findings are in controller-review/parse-diagnoses.json. No template was repaired
or silently assigned last-key-wins semantics to make it pass.

348 potential pairs across 18 source lineages remain for semantic review. No full
raw/parsed/intrinsic-normalized template match was found. This DOES NOT prove
independence or absence of contamination. Keep the five previous CFN lineage
exclusions, two TF quarantines and all other source/project/semantic holds.
Cross-format/property/layout similarities are leads and not attribution proof.
No grouped split, release approval, model choice or LoRA training is claimed.

controller-review/ also records missing CloudFormation clarification cases and
the format/readiness imbalance to address before model/prompt selection.
""")
    if analysis["benchmark_rows"] != 153 or analysis["leads"] != 348:
        raise ValueError("Handoff text no longer matches screening")
    return seal(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("snapshot", "publication", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    print(json.dumps(run(parser.parse_args())))


if __name__ == "__main__":
    main()
