"""Screen every source/candidate against pinned IaCGen; leads never clear a split."""

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path

import yaml
import d01_shapes as shapes
from expansion import bp
from iacgen_snapshot import REVISION, safe_path

INTRINSIC_TAGS = {"!Base64", "!Cidr", "!FindInMap", "!GetAtt", "!GetAZs", "!ImportValue",
    "!Join", "!Select", "!Split", "!Sub", "!Transform", "!And", "!Equals", "!If", "!Not",
    "!Or", "!Length", "!ToJsonString"}
STRONG_REASONS = {"raw", "parsed", "intrinsic_normalized"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def lines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n")


def table(path, rows, fields):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def verify_manifest(root, name, expected=None):
    path = root / name
    if expected is not None and sha(path.read_bytes()) != expected:
        raise ValueError("Manifest pin mismatch")
    for relative, digest in read(path).items():
        safe_path(relative)
        file = root / relative
        if file.is_symlink() or not file.resolve().is_relative_to(root.resolve()) or sha(file.read_bytes()) != digest:
            raise ValueError("Snapshot file differs: " + relative)


def normalized(value):
    """Expand CFN tag spellings only; preserve lists, values and logical IDs."""
    if isinstance(value, list):
        return [normalized(v) for v in value]
    if not isinstance(value, dict):
        return value
    if len(value) == 1:
        key, val = next(iter(value.items()))
        if key in {"!Ref", "!Condition"}:
            return {key[1:]: normalized(val)}
        if key in INTRINSIC_TAGS:
            if key == "!GetAtt" and isinstance(val, str):
                val = val.split(".", 1)
            return {"Fn::" + key[1:]: normalized(val)}
    return {key: normalized(val) for key, val in value.items()}


def program(code, fmt, request, **identity):
    if not code:
        return (dict(identity, format=fmt, request_only=True), Counter(), set(), shapes.shingles(request, 3))
    result = shapes.program(code, fmt, request, **identity)
    if "error" not in result[0] and fmt == "cloudformation":
        obj = yaml.load(code, Loader=shapes.ShapeLoader)
        result[0]["intrinsic_normalized"] = bp.digest(normalized(obj))
    return result


def compare(left, right):
    result = shapes.compare(left, right)
    a, b = left[0], right[0]
    if a.get("intrinsic_normalized") and a["intrinsic_normalized"] == b.get("intrinsic_normalized"):
        if result is None:
            raise ValueError("Normalized match unexpectedly lost its structural lead")
        result["reasons"].append("intrinsic_normalized")
    return result


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def user_text(student):
    return "\n".join(turn["content"] for turn in student["conversation"] if turn["role"] == "user")


def load_local(args):
    bank = args.bank
    verify_manifest(bank, "content-manifest.json", "e791a9d6d338c2e7eceadad2d2cc9ea4ad6881a63425dc28c200e343f951e3f8")
    seeds = {row["id"]: row for row in lines(bank / "seeds.jsonl")}
    if len(seeds) != 78:
        raise ValueError("Unexpected source bank")
    publication = read(args.publication / "publication-manifest.json")
    for prefix, pins in publication["packet_pins"].items():
        verify_manifest(args.publication / prefix, "metadata/content-manifest.json", pins["content_manifest_sha256"])
    if sha((args.publication / "index.csv").read_bytes()) != publication["files"]["index.csv"]:
        raise ValueError("Combined index changed")
    index = csv_rows(args.publication / "index.csv")
    if len(index) != len({r["id"] for r in index}) or len(index) != 232:
        raise ValueError("Unexpected current publication inventory")
    output, descendants = [], []

    def add_files(identity, sid, fmt, request, files, cohort, kind):
        if not files:
            return
        if len(files) != 1:
            raise ValueError("Multi-file project needs an explicit screening adapter")
        filename, code = next(iter(files.items()))
        output.append(program(code, fmt, request, id=identity, source=sid, cohort=cohort, kind=kind,
            template=shapes.template(filename), file_hashes={filename: sha(code.encode())}))

    for sid, seed in sorted(seeds.items()):
        add_files("bank:" + sid, sid, seed["source_format"], (seed["source_request"] or {}).get("input", ""), seed["files"], "bank", "reference")
    for row in index:
        sid, identifier = row["source"], row["id"]
        if sid not in seeds:
            raise ValueError("Unknown source lineage")
        student = read(args.publication / row["input"])
        request = user_text(student)
        output.append(program("", row["format"], request, id="case:" + identifier + ":request", source=sid, cohort="published", kind="request"))
        add_files("case:" + identifier + ":attachment", sid, row["format"], request, student["files"], "published", "attachment")
        if row["code"]:
            folder = args.publication / row["code"]
            files = {str(p.relative_to(folder)): p.read_bytes().decode() for p in folder.rglob("*") if p.is_file()}
            add_files("case:" + identifier + ":target", sid, row["format"], request, files, "published", "target")
        descendants.append(dict(id=identifier, source=sid, scope="published"))
    if args.pilot:
        manifest = read(args.pilot / "recovery-manifest.json")
        for name, digest in manifest["files"].items():
            if sha((args.pilot / safe_path(name)).read_bytes()) != digest:
                raise ValueError("Raw pilot recovery changed")
        for batch in ("dialog", "positive"):
            for row in lines(args.pilot / batch / "rows.jsonl"):
                identifier, sid, fmt = row["id"], row["source"], row["gold"]["output_format"]
                if sid not in seeds:
                    raise ValueError("Unknown pilot parent")
                request = user_text(row["student"])
                output.append(program("", fmt, request, id="pilot:" + identifier + ":request", source=sid, cohort="draft", kind="request"))
                add_files("pilot:" + identifier + ":attachment", sid, fmt, request, row["student"]["files"], "draft", "attachment")
                add_files("pilot:" + identifier + ":target", sid, fmt, request, row["files"], "draft", "target")
                descendants.append(dict(id=identifier, source=sid, scope="draft_unreviewed"))
    if len({p[0]["id"] for p in output}) != len(output):
        raise ValueError("Program ID collision")
    return output, descendants


def run(args):
    result = read(args.snapshot / "snapshot-result.json")
    if result["revision"] != REVISION or not result["prior_prompts_match_after_documented_outer_trim"] or result["prior_template_hashes_match"] != 153:
        raise ValueError("Unexpected benchmark snapshot")
    verify_manifest(args.snapshot, "snapshot-manifest.json", result["source_manifest_sha256"])
    benchmarks = [program((args.snapshot / "source" / row["path"]).read_bytes().decode(), "cloudformation", row["prompt"],
        id=row["id"], cohort="iacgen", kind="benchmark", path=row["path"], template=shapes.template(row["path"]))
        for row in lines(args.snapshot / "benchmark-records.jsonl")]
    local, descendants = load_local(args)
    triage = read(args.publication / "g02-triage/triage.json")["sources"]
    leads, failures, coverage = [], [], []
    exact_sources, source_leads, source_exact = set(), Counter(), Counter()
    for benchmark in benchmarks:
        hits = 0
        for candidate in local:
            match = compare(candidate, benchmark)
            if match is None:
                continue
            source = candidate[0]["source"]
            exact = bool(STRONG_REASONS.intersection(match["reasons"]))
            exact_sources.update([source] if exact else [])
            source_leads[source] += 1
            source_exact[source] += exact
            leads.append(dict(local=match["pair"][0], benchmark=match["pair"][1], source=source,
                reasons=";".join(match["reasons"]), full_code_match=exact, cross_format=match["cross_format"],
                code_jaccard=match["code"], request_jaccard=match["request"], fields_jaccard=match["fields"],
                field_containment=match["containment"], disposition="exclude_benchmark_template_lineage" if exact else "PENDING_SEMANTIC_REVIEW"))
            hits += 1
        meta = benchmark[0]
        coverage.append(dict(id=meta["id"], path=meta["path"], parsed="error" not in meta, error=meta.get("error", ""),
            comparisons=len(local), leads=hits))
    for meta, *_ in [*benchmarks, *local]:
        if "error" in meta:
            failures.append(dict(id=meta["id"], cohort=meta["cohort"], error=meta["error"], sha256=meta["raw"]))
    dispositions = []
    for sid, existing in sorted(triage.items()):
        prior = existing["disposition"]
        disposition = prior if prior.startswith("exclude_") or sid not in exact_sources else "exclude_iacgen_template_and_descendants"
        dispositions.append(dict(source=sid, existing_disposition=prior, iacgen_full_code_matches=source_exact[sid],
            iacgen_leads=source_leads[sid], recommended_disposition=disposition, eligible=False,
            review="EXACT_TEMPLATE_EXCLUSION" if sid in exact_sources else "PENDING_SEMANTIC_REVIEW"))
    for row in descendants:
        row.update(iacgen_full_match_lineage=row["source"] in exact_sources, training_ready=False)
    report = dict(version="magi.iacgen.exclusion.i01.1", revision=REVISION,
        snapshot_manifest_sha256=result["source_manifest_sha256"], publication_manifest_sha256=sha((args.publication / "publication-manifest.json").read_bytes()),
        script_sha256=sha(Path(__file__).read_bytes()), shape_helper_sha256=sha(Path(shapes.__file__).read_bytes()),
        parsers=dict(hcl2=shapes.hcl2.__version__, yaml=yaml.__version__),
        benchmark_rows=len(benchmarks), benchmark_parsed=sum("error" not in x[0] for x in benchmarks),
        benchmark_parse_failures=sum("error" in x[0] for x in benchmarks),
        local_programs=len(local), local_code_programs=sum(not x[0].get("request_only") for x in local),
        local_parse_failures=sum("error" in x[0] for x in local), sources=len(triage),
        local_by_cohort_kind=dict(Counter(x[0]["cohort"] + "/" + x[0]["kind"] for x in local)),
        comparisons=len(benchmarks) * len(local), leads=len(leads), full_code_match_pairs=sum(r["full_code_match"] for r in leads),
        exact_template_source_lineages=sorted(exact_sources), descendants_by_scope=dict(Counter(r["scope"] for r in descendants)),
        accepted=0, independent_groups=0, training_ready=False, formal_benchmark_allowed=False,
        limitations=["Full snapshot comparison is not semantic clearance, pretraining decontamination or proof of independence.",
            "Sparse AWS boilerplate and property/layout overlap remain weak leads; do not attribute copying from those alone.",
            "No Terraform/CloudFormation translation equivalence or macro/reference evaluation is claimed.",
            "All prior exclusions/quarantines and unresolved comparisons with other benchmarks remain.",
            "The 32 pilot drafts are unreviewed and outside the published 232-case corpus."])
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / "report.json", report)
    save(args.output / "programs.json", [x[0] for x in [*benchmarks, *local]])
    table(args.output / "leads.csv", leads, ["local", "benchmark", "source", "reasons", "full_code_match", "cross_format", "code_jaccard", "request_jaccard", "fields_jaccard", "field_containment", "disposition"])
    table(args.output / "coverage.csv", coverage, ["id", "path", "parsed", "error", "comparisons", "leads"])
    table(args.output / "parse-failures.csv", failures, ["id", "cohort", "error", "sha256"])
    table(args.output / "source-dispositions.csv", dispositions, list(dispositions[0]))
    table(args.output / "descendants.csv", descendants, list(descendants[0]))
    manifest = {p.name: sha(p.read_bytes()) for p in args.output.iterdir()}
    save(args.output / "content-manifest.json", manifest)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("snapshot", "bank", "publication", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--pilot", type=Path)
    print(json.dumps(run(parser.parse_args())))


if __name__ == "__main__":
    main()
