"""D01 static duplicate screening. No code execution, template expansion or grouping verdicts."""

import csv
import itertools
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

import hcl2
import yaml

from expansion import (
    BANK,
    F01,
    REV,
    WORK,
    F_PIN,
    PIN,
    R_PIN,
    bp,
    inputs,
    lines,
    read,
    save,
    sha,
)

VERSION = "magi.paired.native-shapes.d01.1"
EXTRA_TYPES = {
    "aws_route": "AWS::EC2::Route",
    "aws_route_table": "AWS::EC2::RouteTable",
    "aws_route_table_association": "AWS::EC2::SubnetRouteTableAssociation",
    "aws_internet_gateway_attachment": "AWS::EC2::VPCGatewayAttachment",
    "aws_vpc_security_group_ingress_rule": "AWS::EC2::SecurityGroupIngress",
    "aws_vpc_security_group_egress_rule": "AWS::EC2::SecurityGroupEgress",
    "aws_nat_gateway": "AWS::EC2::NatGateway",
    "aws_eip": "AWS::EC2::EIP",
    "aws_s3_bucket_policy": "AWS::S3::BucketPolicy",
    "aws_iam_policy": "AWS::IAM::ManagedPolicy",
    "aws_iam_role_policy": "AWS::IAM::RolePolicy",
    "aws_lambda_permission": "AWS::Lambda::Permission",
    "aws_sns_topic_subscription": "AWS::SNS::Subscription",
}
TYPE_HINTS = {**dict(bp.TYPE_PAIRS.values()), **EXTRA_TYPES}


class MissingResourceType(ValueError):
    pass


class DuplicateKey(ValueError):
    pass


class ShapeLoader(bp.CfnLoader):
    """Safe loader with duplicate-key detection and opaque custom tags."""

    def construct_mapping(self, node, deep=False):
        obj = super().construct_mapping(node, deep)
        if len(obj) != len(node.value):
            raise DuplicateKey()
        return obj


def opaque_tag(loader, tag, node):
    if isinstance(node, yaml.MappingNode):
        value = loader.construct_mapping(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node)
    else:
        value = loader.construct_scalar(node)
    return {"!" + tag: value}


ShapeLoader.add_multi_constructor("!", opaque_tag)


def layout(value):
    """Preserve every keyed path and repeated block/list, suppress scalar values."""
    if isinstance(value, dict):
        return ("map", tuple(sorted((k, layout(v)) for k, v in value.items())))
    if isinstance(value, list):
        return ("list", tuple(map(layout, value)))
    return ("scalar",)


def cfn_resources(resources):
    for name, item in resources.items():
        if name.startswith("Fn::ForEach::"):
            # Inspect definitions once without resolving or expanding the loop.
            yield "transform", "Fn::ForEach", {"body": item}, {}
            yield from cfn_resources(item[2])
        else:
            kind = item.get("Type")
            if not isinstance(kind, str) or not kind:
                raise MissingResourceType()
            yield "resource", kind, item.get("Properties", {}), {
                key: val
                for key, val in item.items()
                if key not in ("Properties", "Type")
            }


def blocks(parsed, fmt):
    if fmt == "cloudformation":
        yield from cfn_resources(parsed["Resources"])
    elif fmt == "terraform":
        for role in ("resource", "data", "ephemeral"):
            for entry in parsed.get(role, []):
                for kind, instances in entry.items():
                    for attrs in instances.values():
                        yield role, kind, attrs, {}
        for entry in parsed.get("module", []):
            for attrs in entry.values():
                yield "module", "module", attrs, {}
    else:
        raise ValueError("unsupported format")


def compact(name):
    return re.sub("[^a-z0-9]", "", name.lower())


def hint(kind):
    # awscc_SERVICE_RESOURCE and AWS::Service::Resource share a spelling.
    if kind.startswith("awscc_"):
        return "aws:" + compact(kind[6:])
    kind = TYPE_HINTS.get(kind, kind)
    if kind.startswith("AWS::"):
        return "aws:" + compact(kind[5:])
    return kind


def extract(code, fmt):
    parsed = (
        bp.read_hcl(code) if fmt == "terraform" else yaml.load(code, Loader=ShapeLoader)
    )
    native, comparable, features = [], [], Counter()
    for role, kind, attrs, extra in blocks(parsed, fmt):
        native.append((role, kind, layout(attrs), layout(extra)))
        names = tuple(sorted(compact(bp.ALIASES.get(k, k)) for k in attrs.keys()))
        comparable.append((role, hint(kind), names))
        features.update((role, hint(kind), name) for name in names)
    if not native:
        raise ValueError("no shape")
    return (
        dict(
            parsed=bp.digest(parsed),
            structure=bp.digest(layout(parsed)),
            native=bp.digest(sorted(native)),
            comparable=bp.digest(sorted(comparable)),
            declarations=len(native),
            attributes=sum(features.values()),
        ),
        features,
    )


def shingles(text, size):
    tokens = re.findall(r"\w+", text.casefold())
    return set(zip(*(tokens[i:] for i in range(size))))


@lru_cache(None)
def signature(code, fmt):
    legacy_parse_error = None
    try:
        bp.read_source(code, fmt)
        legacy_error = None
    except Exception as exc:
        legacy_error = type(exc).__name__
        try:
            bp.code_fingerprint(code, fmt)
        except Exception as parse_exc:
            legacy_parse_error = type(parse_exc).__name__
    try:
        meta, features = extract(code, fmt)
    except Exception as exc:
        # Never serialize a parser message, which can contain benchmark text.
        meta, features = dict(error=type(exc).__name__), Counter()
    meta.update(
        raw=sha(code.encode()),
        format=fmt,
        legacy_error=legacy_error,
        legacy_parse_error=legacy_parse_error,
    )
    return meta, features, shingles(code, 4)


def program(code, fmt, request, **identity):
    meta, features, grams = signature(code, fmt)
    return {**identity, **meta}, features, grams, shingles(request, 3)


def similarity(a, b):
    shared = len(a & b)
    return shared / max(1, len(a) + len(b) - shared)


def compare(left, right):
    a, x, code_a, req_a = left
    b, y, code_b, req_b = right
    reasons = [
        k
        for k in ("raw", "parsed", "structure", "native", "comparable")
        if a.get(k) and a[k] == b.get(k)
    ]
    if a.get("template") and a["template"] == b.get("template"):
        reasons.append("template_basename")
    if a.get("repository") and a["repository"] == b.get("repository"):
        reasons.append("repository")
    if a.get("family") and a["family"] == b.get("family"):
        reasons.append("bank_family")
    code, request = similarity(code_a, code_b), similarity(req_a, req_b)
    if code >= 0.40:
        reasons.append("code")
    if request >= 0.45:
        reasons.append("request")
    small, large = (x, y) if len(x) <= len(y) else (y, x)
    shared = sum(min(n, large.get(k, 0)) for k, n in small.items())
    fields = shared / max(1, a.get("attributes", 0) + b.get("attributes", 0) - shared)
    distinct = len(x.keys() & y.keys())
    if fields >= 0.60 and distinct >= 2:
        reasons.append("fields")
    containment = shared / max(1, min(a.get("attributes", 0), b.get("attributes", 0)))
    if containment >= 0.85 and distinct >= 4:
        reasons.append("field_containment")
    # Preserve sparse shape collisions as weak leads, never auto-merge.
    if reasons:
        return dict(
            pair=[a["id"], b["id"]],
            reasons=reasons,
            cross_format=a["format"] != b["format"],
            fields=round(fields, 4),
            containment=round(containment, 4),
            code=round(code, 4),
            request=round(request, 4),
        )


def template(name):
    basename = re.sub(r"_\d+$", "", Path(name).name.casefold())
    return (
        None
        if basename in ("", "main.tf", "variables.tf", "outputs.tf")
        else bp.digest(basename)
    )


def benchmarks(registry):
    for item in registry["datasets"]:
        dataset = item["source"]
        path = WORK / "rights" / (dataset + ".csv")
        if sha(path.read_bytes()) != item["sha256"]:
            raise ValueError("benchmark hash mismatch")
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        if len(rows) != item["records"]:
            raise ValueError("unexpected benchmark length")
        for number, row in enumerate(rows, 1):
            fmt = row.get("type", "terraform")
            for column in (
                ["Reference output"]
                if dataset == "iac-eval"
                else ["initial", "expected"]
            ):
                code = row[column]
                if not code.strip():
                    continue
                fenced = code.startswith("```")
                if fenced:
                    if code.rstrip().splitlines()[-1].strip() != "```":
                        raise ValueError("unclosed fence")
                    code = "\n".join(code.rstrip().splitlines()[1:-1])
                yield program(
                    code,
                    fmt,
                    row.get("Prompt", row.get("utterance", "")),
                    id=f"{dataset}:{number}:{column}",
                    cohort=dataset,
                    fenced=fenced,
                    repo_name_hash=(
                        bp.digest(row["source_repo"].casefold())
                        if row.get("source_repo")
                        else None
                    ),
                    template=template(row.get("source", "")),
                    cell_sha256=sha(row[column].encode()),
                )


def one(files):
    if len(files) != 1:
        raise ValueError("expected a pinned single-file project")
    return next(iter(files.values()))


def candidates(seeds, old, bindings):
    for sid, seed in sorted(seeds.items()):
        p = seed["provenance"]
        yield program(
            one(seed["files"]),
            seed["source_format"],
            (seed["source_request"] or {}).get("input", ""),
            id="bank:" + sid,
            cohort="bank",
            source=sid,
            family=seed["family"],
            repository=p["repo"].casefold(),
            template=template(p["file_path"]),
        )
    for rid, row in sorted(old.items()):
        if row["code"]:
            path = F01 / row["code"]
            files = {p.name: p.read_bytes().decode() for p in path.iterdir()}
            if any(
                (REV / row["code"] / name).read_bytes() != code.encode()
                for name, code in files.items()
            ):
                raise ValueError("reviewed project mismatch")
            yield project("F01", row, files, seeds)
    for shard in ("a", "b", "cfn", "writer"):
        path = WORK / "integrated" / shard / "records.jsonl"
        bindings[shard] = sha(path.read_bytes())
        if bindings[shard] != read(path.with_name("manifest.json"))["records.jsonl"]:
            raise ValueError("integrated records manifest mismatch")
        for row in lines(path):
            if row["files"]:
                yield project("D01", row, row["files"], seeds)


def project(cohort, row, files, seeds):
    request = "\n".join(
        t["content"] for t in row["student"]["conversation"] if t["role"] == "user"
    )
    fmt = row["gold"]["output_format"]
    if row["source"] not in seeds or fmt not in ("terraform", "cloudformation"):
        raise ValueError("unbound project")
    return program(
        one(files),
        fmt,
        request,
        id=cohort + ":" + row["id"],
        source=row["source"],
        cohort=cohort,
        language=row["language"],
        project_sha256=bp.digest(files),
        template=template(next(iter(files))),
    )


def audit():
    registry = read(BANK / "collection-evidence/benchmark-exclusions.json")
    external = list(benchmarks(registry))
    bindings = {}
    local = list(candidates(*inputs(), bindings))
    inventory = {p[0]["id"]: p[0] for p in local + external}
    counts = Counter(m["cohort"] for m in inventory.values())
    if len(external) != 1876 or [counts[k] for k in ("bank", "F01", "D01")] != [
        78,
        42,
        74,
    ]:
        raise ValueError("unexpected corpus size")
    if len(inventory) != len(local) + len(external):
        raise ValueError("duplicate ID")
    for cohort in ("F01", "D01"):
        counts[cohort + "_projects"] = len(
            {m["project_sha256"] for m in inventory.values() if m["cohort"] == cohort}
        )
    for name, programs in [("local", local), ("benchmark", external)]:
        counts[name + "_legacy_parse_failures"] = sum(
            bool(p[0]["legacy_parse_error"]) for p in programs
        )
        counts[name + "_legacy_unavailable"] = sum(
            bool(p[0]["legacy_error"]) for p in programs
        )
        counts[name + "_unavailable"] = sum("error" in p[0] for p in programs)
        counts[name + "_recovered"] = sum(
            bool(p[0]["legacy_error"]) and "error" not in p[0] for p in programs
        )
        counts[name + "_newly_flagged"] = sum(
            not p[0]["legacy_error"] and "error" in p[0] for p in programs
        )
    internal = [
        lead
        for a, b in itertools.combinations(local, 2)
        if a[0]["source"] != b[0]["source"] and (lead := compare(a, b))
    ]
    holds = [
        lead for a, b in itertools.product(local, external) if (lead := compare(a, b))
    ]
    for key, items in [("internal", internal), ("external", holds)]:
        counts[key] = len(items)
        counts[key + "_cross_format"] = sum(m["cross_format"] for m in items)
    lineage = defaultdict(list)
    for p, *_ in local:
        lineage[p["source"]].append(p["id"])
    repo_overlap = {}
    for repo in sorted({m["repository"] for m, *_ in local if "repository" in m}):
        label_hash = bp.digest(repo.split("/")[-1])
        ids = [m["id"] for m, *_ in external if m.get("repo_name_hash") == label_hash]
        if ids:
            repo_overlap[repo] = dict(
                sources=[m["source"] for m, *_ in local if m.get("repository") == repo],
                benchmark_ids=ids,
            )
    counts["external_sources_with_pair_hits"] = len(
        {inventory[m["pair"][0]]["source"] for m in holds}
    )
    counts["external_programs_with_pair_hits"] = len({m["pair"][1] for m in holds})
    return dict(
        version=VERSION,
        helper_sha256=sha(Path(__file__).read_bytes()),
        parsers=dict(hcl2=hcl2.__version__, yaml=yaml.__version__),
        inputs=dict(
            bank_manifest=PIN,
            f01_manifest=F_PIN,
            rev_manifest=R_PIN,
            benchmarks=registry["datasets"],
            integrated_records_sha256=bindings,
        ),
        counts=dict(counts),
        programs=inventory,
        lineage=lineage,
        internal_leads=internal,
        external_holds=holds,
        repository_name_review=repo_overlap,
        independent_groups=0,
        split=None,
        method=[
            "CSV data row numbers start at 1. Strip enclosing markdown fences. Preserve cell and code hashes.",
            "Compare all local programs across source lineages and each against every benchmark program.",
            "Raw, parsed, whole keyed structure and unordered declaration layout hashes. Native layouts retain repeated blocks, helper and nested fields. No scalar values in layouts.",
            "Comparable multiset of roles, type hints and top-level attribute names using BP aliases and compact spelling. Additional aliases are screening hints only.",
            "Multiset Jaccard >=0.60 over role/type/field with >=2 distinct shared tokens, or equal comparable shape. Weak sparse collisions require review.",
            "Also retain field containment >=0.85 of smaller attribute multiset with >=4 distinct shared tokens, for fragments.",
            "Unicode word Jaccard for code 4-grams >=0.40 or request 3-grams >=0.45. Project requests concatenate user turns.",
            "Shared bank family or repo and non-generic template basename matches are leads. Benchmark repository short-name overlaps are separate review cohorts. No automatic union.",
        ],
        type_hints=TYPE_HINTS,
        limitations=[
            "Screen only. Keep prior holds. All failures and hits need review before splitting. A missing hit cannot establish independence.",
            "Custom YAML tags are opaque. No transforms, modules, expressions, references or multiplicities evaluated. No native validation.",
            "Cross-format mapping is partial. No translation equivalence, prompt-template or semantic clearance. IaCGen corpus unavailable.",
        ],
    )


if __name__ == "__main__":
    result = audit()
    save(WORK / "shapes" / "audit.json", result)
    print(result["counts"])
