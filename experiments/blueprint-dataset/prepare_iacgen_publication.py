"""Add sealed evaluation-only I01 evidence to the unchanged 232-case publication."""

import argparse
import json
from pathlib import Path
import shutil

from prepare_expansion_publication import load_packet, sha, csv_bytes, csv_read, json_bytes

ZIP_SHA = "1523cfd91d42070419de2392d3537a28ff7f98cb8d8bf8fa7a7686d66c872e74"
MANIFEST_SHA = "0364054b16501a27bb429d27b389970a4bd3a75417de09ef0db5fea71c42d7b7"


def prepare(args):
    data = load_packet(args.i01, ZIP_SHA, MANIFEST_SHA, 283)
    previous = json.loads((args.previous / "publication-manifest.json").read_bytes())
    if previous["unique_candidates"] != 232:
        raise ValueError("Unexpected base publication")
    for name, digest in previous["files"].items():
        if sha((args.previous / name).read_bytes()) != digest:
            raise ValueError("Previous publication changed: " + name)
    if set(previous["files"]) | {"publication-manifest.json", "dataset-metadata.json"} != {p.name for p in args.previous.iterdir()}:
        raise ValueError("Unbound previous publication file")
    report = json.loads(data["analysis/report.json"])
    if report["benchmark_rows"] != 153 or report["benchmark_parse_failures"] != 7 or report["leads"] != 348 or report["full_code_match_pairs"]:
        raise ValueError("Unexpected I01 evidence scope")
    args.output.mkdir(parents=True, exist_ok=False)
    for name in previous["files"]:
        shutil.copyfile(args.previous / name, args.output / name)
    shutil.copyfile(args.i01, args.output / "iacgen-exclusion-i01.zip")
    for source, target in [("analysis/leads.csv", "iacgen-leads.csv"),
            ("analysis/source-dispositions.csv", "iacgen-source-dispositions.csv"),
            ("controller-review/format-readiness-coverage.csv", "format-readiness-coverage.csv"),
            ("analysis/report.json", "iacgen-screening.json")]:
        (args.output / target).write_bytes(data[source])
    coverage = csv_read(data["analysis/coverage.csv"])
    for row in coverage:
        if "source/" + row["path"] not in data:
            raise ValueError("Unresolved benchmark reference")
        row["path"] = "iacgen-exclusion-i01/source/" + row["path"]
    (args.output / "iacgen-coverage.csv").write_bytes(csv_bytes(coverage))
    findings = []
    for row in json.loads(data["controller-review/parse-diagnoses.json"]):
        if "source/" + row["path"] not in data:
            raise ValueError("Unresolved failed benchmark reference")
        findings.append(dict(id=row["id"], path="iacgen-exclusion-i01/source/" + row["path"],
            error=row["error"], line=row.get("line", ""), duplicate_keys=json.dumps(row["duplicate_keys"], ensure_ascii=False),
            problem=row.get("problem", ""), sha256=row["sha256"], template_changed=False, valid_reference_claimed=False))
    (args.output / "iacgen-parser-findings.csv").write_bytes(csv_bytes(findings))
    readme = (args.output / "README.md").read_text()
    old = "Other unresolved leads, 12 benchmark parse failures and IaCGen coverage remain\npending. Absence of a matched duplicate does not establish independence."
    if readme.count(old) != 1:
        raise ValueError("Unexpected base README scope")
    readme = readme.replace(old, "Other unresolved leads and 12 Multi-IaC-Eval parse failures remain pending.\nI01 now covers all 153 pinned IaCGen templates: 146 parsed and seven received\nraw/token comparisons only. Its 348 potential pairs remain for semantic review.\nAbsence of a matched duplicate does not establish independence.")
    readme += """

## I01 exclusion supplement

The candidate count remains **232**. iacgen-exclusion-i01/ is evaluation-only
source/exclusion evidence, never training seeds or student attachments.
iacgen-coverage.csv links all 153 original references; iacgen-leads.csv lists
348 leads across 18 parent source lineages, not 348 new examples or confirmed
duplicates. iacgen-parser-findings.csv records the seven original syntax/key
ambiguities without changing upstream files. No complete code match was found;
all previous holds and exclusions remain. No grouped split was cleared.

The upload preserves all 3,190 sealed packet files. format-readiness-coverage.csv
also shows the missing CloudFormation clarification cases to add before model
selection. The 32 raw pilot drafts remain separate and unapproved.
"""
    (args.output / "README.md").write_text(readme)
    audit = json.loads((args.output / "dataset-audit.json").read_bytes())
    audit.update(exclusion_i01=report, sealed_files_preserved=3190)
    (args.output / "dataset-audit.json").write_bytes(json_bytes(audit))
    metadata = json.loads((args.previous / "dataset-metadata.json").read_bytes())
    metadata["description"] = metadata["description"].replace("2,907", "3,190") + (
        " I01 adds evaluation-only exclusion evidence for all 153 pinned IaCGen cases: "
        "146 parsed, seven original syntax/key ambiguities and 348 unresolved leads across "
        "18 source lineages. No new candidate IDs, independence clearance or training approval.")
    (args.output / "dataset-metadata.json").write_bytes(json_bytes(metadata))
    pins = dict(previous["packet_pins"], **{"iacgen-exclusion-i01": dict(zip_sha256=ZIP_SHA,
        content_manifest_sha256=MANIFEST_SHA, sealed_files=283)})
    manifest = dict(files={p.name: sha(p.read_bytes()) for p in args.output.iterdir() if p.name != "dataset-metadata.json"},
        previous_publication_manifest_sha256=sha((args.previous / "publication-manifest.json").read_bytes()),
        publication_tool_sha256=sha(Path(__file__).read_bytes()), packet_pins=pins, sealed_files_preserved=3190,
        top_csv_rows={p.name: len(csv_read(p.read_bytes())) for p in args.output.glob("*.csv")},
        unique_candidates=232, training_ready=False, formal_benchmark_allowed=False,
        archive_entries="flat; Kaggle supplies each archive filename stem")
    (args.output / "publication-manifest.json").write_bytes(json_bytes(manifest))
    return dict(unique_candidates=232, sealed_files_preserved=3190, i01_evaluation_only=True,
        publication_manifest_sha256=sha((args.output / "publication-manifest.json").read_bytes()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("previous", "i01", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    print(json.dumps(prepare(parser.parse_args())))


if __name__ == "__main__":
    main()
