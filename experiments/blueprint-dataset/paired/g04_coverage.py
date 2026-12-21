"""Measure parser coverage independently of match counts, screen pilot descendants."""
from collections import Counter

from d01_integrate import h
from expansion import BANK, HERE, WORK, OUT, lines, read, save, write_lines, check_manifest, PIN
from iacgen_exclusion import program, user_text, compare, verify_manifest, shapes, STRONG_REASONS

AUDIT_SHA = "5acb9fd37cbf269fa3aad252251a96efffe997db837581a46c1dc39e01224b87"
I01 = OUT.parent / "iacgen-exclusion-20261221-i01"
I01_SHA = "0364054b16501a27bb429d27b389970a4bd3a75417de09ef0db5fea71c42d7b7"


def measure(local, external):
    result = {"local": len(local), "external": len(external)}
    for field in ("raw", "parsed"):
        left, right = (Counter(x[field] for x in seq if x.get(field)) for seq in (local, external))
        result[field] = dict(local_available=sum(left.values()), external_available=sum(right.values()),
                             compared_pairs=sum(left.values())*sum(right.values()),
                             equal_pairs=sum(n*right[v] for v,n in left.items()))
    result["failed"] = sorted(x["id"] for x in external if "error" in x)
    return result


def reference_inventory():
    path = WORK/"shapes/audit.json"
    assert h(path) == AUDIT_SHA
    audit = read(path)
    assert h(HERE/"d01_shapes.py") == audit["helper_sha256"]
    check_manifest(BANK, "content-manifest.json", PIN)
    programs = audit["programs"]
    local = [d for d in programs.values() if "source" in d]
    external = [d for d in programs.values() if "source" not in d]
    assert len(local) == 194 and len(external) == 1876
    result = measure(local, external)
    registry = read(BANK/"collection-evidence/benchmark-exclusions.json")
    benchmarks = list(shapes.benchmarks(registry))
    assert len(benchmarks) == len(external)
    for meta,*_ in benchmarks:
        for key in ("cell_sha256", "raw", "parsed", "error"):
            assert programs[meta["id"]].get(key) == meta.get(key)
    verify_manifest(I01, "metadata/content-manifest.json", I01_SHA)
    refs = [program((I01/"source"/entry["path"]).read_bytes().decode(), "cloudformation",
                    entry["prompt"], id=entry["id"], cohort="iacgen", template=shapes.template(entry["path"]))
            for entry in lines(I01/"benchmark-records.jsonl")]
    assert len(refs) == 153 and sum("error" in x[0] for x in refs) == 7
    return result, benchmarks, refs


def screen(rows, folder):
    result, benchmarks, refs = reference_inventory()
    entries = []
    for r in rows:
        text = user_text(r["student"])
        for kind, files in [("request", {}), ("project", r["files"]), ("attachment", r["student"]["files"])]:
            if not files and kind != "request":
                continue
            assert len(files) <= 1
            entries.append(program(next(iter(files.values()), ""), r["gold"]["output_format"], text,
                                   id=r["id"] + "/" + kind, source=r["source"], kind=kind,
                                   template=shapes.template(next(iter(files), ""))))
    assert len({e[0]["id"] for e in entries}) == len(entries)
    assert not any("error" in e[0] for e in entries)
    report = dict(shapes_pin=AUDIT_SHA, prior_program_coverage=result, i01_pin=I01_SHA, pilot_rows=len(rows),
                  entry_counts=Counter(x[0]["kind"] for x in entries), comparisons={}, accepted=0, split=None,
                  audited_independent_groups=0, eligibility="HELD", semantic_clearance=False)
    leads = []
    for group, external in [("iac_eval_and_multi",benchmarks), ("iacgen",refs)]:
        pairs = 0
        strong = 0
        for candidate in entries:
            for reference in external:
                match = compare(candidate, reference)
                if match:
                    close = bool(STRONG_REASONS.intersection(match["reasons"]))
                    strong += int(close)
                    pairs += 1
                    leads.append(dict(match, source=candidate[0]["source"], benchmark=group,
                                      disposition="EXCLUDE_MATCH" if close else "PENDING_SEMANTIC_REVIEW"))
        report["comparisons"][group] = dict(measure([x[0] for x in entries], [x[0] for x in external]),
                                           all_pairs=len(entries)*len(external), leads=pairs, strong=strong)
    save(folder/"screen.json", report)
    write_lines(folder/"pilot-signatures.jsonl", [x[0] for x in entries])
    write_lines(folder/"pilot-leads.jsonl", leads)
    return report
