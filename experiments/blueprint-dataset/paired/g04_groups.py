"""Offline, pre-split comparisons. Weak overlap does not merge unrelated sources."""
from collections import Counter
from itertools import combinations

from expansion import WORK, check_manifest, save, write_lines
from g04_i01 import local_inputs, verify_pins, signature
from iacgen_exclusion import STRONG_REASONS, user_text, compare, csv_rows
from d01_integrate import digest
from d01_packet import table

I01_REPORT = '4f3de795dfa850432c8899b446c0cbbcb5cc78d97cf1fe0996458fa16ecff897'


def reason_for_hold(hit):
    reasons = set(hit["reasons"])
    if STRONG_REASONS & reasons:
        return "hold_exact_program"
    if hit["request"] == 1:
        return "review_identical_request_shingles"
    if hit["cross_format"]:
        return "review_cross_format"
    return "review_similarity"


def propagate(groups, links):
    """Apply transitive holds on an independent copy, never count a verified group."""
    joined = dict(groups)
    for left, right in links:
        keep, drop = sorted((joined[left], joined[right]))
        if keep != drop:
            for sid, current in joined.items():
                if current == drop:
                    joined[sid] = keep
    return joined


def assess(rows, target):
    verify_pins()
    source_dir = WORK / 'g04_i01'
    check_manifest(source_dir, 'content-manifest.json', I01_REPORT)
    sources = {v["source"]: v for v in csv_rows(source_dir / 'sources.csv')}
    inputs, inventory = local_inputs()
    baseline = {k: v for k, v in inputs.items() if v["cohort"] != "draft"}
    inventory = {k: v for k, v in inventory.items() if v["cohort"] != "draft"}
    assert len(inventory) == 232
    pilot = {}
    for r in rows:
        key = r["id"]
        assert key not in inventory
        parent = inventory[r["parent_id"]]
        assert parent["source"] == r["source"] and parent["language"] == r["language"]
        inventory[key] = dict(id=key, source=r["source"], cohort="pilot", format=r["gold"]["output_format"],
                              scenario=r["scenario"], language=r["language"], ready=r["gold"]["ready"])
        for kind, files in [("request", {}), ("project", r["files"]), ("attachment", r["student"]["files"])]:
            if not files and kind != "request":
                continue
            assert len(files) <= 1
            filename, code = next(iter(files.items())) if files else (None, "")
            pilot[key + "/" + kind] = dict(cohort="pilot", kind=kind, source=r["source"], filename=filename,
                                            code=code, fmt=r["gold"]["output_format"], request=user_text(r["student"]))
    assert len(rows) <= 96 and len(pilot) >= len(rows)
    entries = {k: signature(k, v) for k,v in {**baseline, **pilot}.items()}
    flags = []
    exact = set()
    counts = Counter()
    for a, b in combinations(entries, 2):
        if a not in pilot and b not in pilot:
            continue
        left, right = entries[a], entries[b]
        s, t = left[0]["source"], right[0]["source"]
        if s == t:
            counts["within_source"] += 1
            continue
        counts["cross_source"] += 1
        if left[0]["kind"] == "request" or right[0]["kind"] == "request":
            if left[0]["kind"] != right[0]["kind"]:
                counts["mixed_request_code_skipped"] += 1
                continue
        hit = compare(left, right)
        counts["compared"] += 1
        if not hit:
            continue
        reason = reason_for_hold(hit)
        if reason == "hold_exact_program":
            exact.add(tuple(sorted((s, t))))
        flags.append(dict(hit, sources=[s, t], action=reason, status="PENDING"))
    initial = {s: v["prior_group"] for s,v in sources.items()}
    joined = propagate(initial, sorted(exact))
    combined = []
    periods = Counter()
    for key,row in inventory.items():
        sid = row["source"]
        held = sources[sid]
        outcome = "ready" if row["ready"] else "inspection" if row["scenario"]=="inspect" else "blocked"
        periods[(row["cohort"], row["format"], row["language"], outcome, row["scenario"])] += 1
        combined.append(dict(**row, state=outcome, prior_group=initial[sid], hold_group=joined[sid],
                             disposition=held["disposition"], grant=held["grant"], i01=held["i01_action"],
                             split="pending", eligible=False, accepted=False, training_ready=False))
    assert len(combined) == len(rows) + 232
    summary = dict(counts=counts, pilot_entries=len(pilot), earlier_entries=len(baseline), records=len(combined),
                   surfaces=Counter(v["state"] for v in combined), sources=len(initial),
                   leads=len(flags), reasons=Counter(v["action"] for v in flags),
                   distinct_lead_source_pairs=len({tuple(sorted(v["sources"])) for v in flags}),
                   exact_source_pairs=sorted(exact), pilot_record_digests={r["id"]:digest(r) for r in rows},
                   independent_groups=0, split=None, accepted=0, benchmark_allowed=False)
    save(target/"group-audit.json",summary)
    table(target/"lineages.csv",combined)
    table(target/"coverage.csv",[dict(cohort=c, format=f, language=l, readiness=o, scenario=s, rows=n)
                                 for (c,f,l,o,s), n in sorted(periods.items())])
    write_lines(target/"internal-leads.jsonl",flags)
    return summary
