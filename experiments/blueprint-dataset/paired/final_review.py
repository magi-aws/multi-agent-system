"""Bind independent post-repair decisions to immutable B01 data. No release or training."""

import argparse
import csv
import difflib
import json
import platform
import re
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import review_run as u
import revision as rev
from review_run import (
    TASKS,
    digest,
    dump,
    jsonl,
    read,
    require,
    sha,
    table,
    tree,
    write,
)

FIRST = "638867f58585cf2032af9e073dc49aa9f86f3929754e2ec5eb3765363cedc13e"
REVISED = "e7741054bee5baf3e6e6483405a78f966692fdba15452555984879557c7899c4"
BASE = "cb9bde79e12515d7e6fd855dac9613638c2907c9"
RUN = "final-review-f01"
WORKERS = {"final_a": 34, "final_b": 34, "final_new": 48}
PACKET = "paired-final-f01"


def raw_lines(path, key="id"):
    """Require LF framing. No reserialization, newline stripping or JSON normalization."""
    raw = path.read_bytes()
    require(raw.endswith(b"\n") and b"\r" not in raw, path)
    lines = raw[:-1].split(b"\n")
    data = u.keyed(map(json.loads, lines), key)
    return data, dict(zip(data, map(digest, lines), strict=True))


def check_assignments(assignments, records):
    require({k: len(v) for k, v in assignments.items()} == WORKERS, "worker sizes")
    require(
        Counter(i for ids in assignments.values() for i in ids)
        == Counter(records.keys()),
        "worker coverage",
    )


def check_diff(base, target, patch, edit):
    # Reconstruct every hunk (including unchanged context and terminal LF state).
    labels = (b"baseline", b"target") if edit else (b"a/main.tf", b"b/main.tf")
    lines = difflib.diff_bytes(
        difflib.unified_diff, base.splitlines(True), target.splitlines(True), *labels
    )
    expected = b"".join(
        line if line.endswith(b"\n") else line + b"\n\\ No newline at end of file\n"
        for line in lines
    )
    require(expected and patch.encode() == expected, "source/attachment diff")
    # Apply only the verified hunks to an isolated file with fixed paths.
    with TemporaryDirectory() as temp:
        path = Path(temp) / "project"
        write(path, base)
        subprocess.run(
            ["git", "apply", "--whitespace=nowarn", "-"],
            cwd=temp,
            check=True,
            input=b"--- a/project\n+++ b/project\n" + expected.split(b"\n", 2)[2],
        )
        require(path.read_bytes() == target, "byte replay")


def check_row(root, r, a, seed, native):
    k = r["id"]
    student = r["student"]
    b = r["gold"]
    code = r["reference_code"]
    actual = {name: digest(text) for name, text in code.items()}
    attachments = {name: digest(text) for name, text in student["files"].items()}
    original = {name: digest(text) for name, text in seed["files"].items()}
    require(a["source"] == seed["id"] == r["source"] and a["reference"] == original, k)
    require(a.get("attached", {}) == attachments == tree(root / "input" / k), k)
    require(a["target"] == actual == tree(root / "code" / k), k)
    require((r["ready"], r["format"]) == (b["ready"], b["output_format"]), k)
    require(r["split"] == "pending" and r["training_ready"] is False, k)
    require(dump(r["catalog"]) == dump({f: b[f] for f in r["catalog"]}), k)
    for f, value in (
        ("input", student),
        ("blueprint", b),
        ("plan", r["implementation_plan"]),
    ):
        if r[f]:
            require(dump(read(root / r[f])) == dump(value), (k, f))
    conv = student["conversation"]
    text = "\n".join(
        " ".join(t[f] for f in ["source_id", "role", "content"]) for t in conv
    )
    require(
        (root / f"input/{k}.txt").read_bytes()
        == (text + "\n" + "\n".join(student["file_sources"])).encode(),
        k,
    )
    if r["origin"] == "original_pair":
        require(len(conv) == 1 and conv[0]["content"] == u.request(seed), k)
    if b["intent"] == "inspect":
        require(not code and not b["questions"] and not b["ready"], k)
        tasks = TASKS[:1]
    elif b["ready"] and not code:
        tasks = TASKS[:1]
    else:
        require(bool(code) == b["ready"] and (code or b["questions"]), k)
        tasks = TASKS
    require(set(r["task_view_hashes"]) == set(tasks), k)
    require(
        bool(code)
        == bool(r["plan"])
        == bool(r["implementation_plan"])
        == bool(r["native_binding"]),
        k,
    )
    if code:
        proof = native["bindings"][r["native_binding"]]
        require(
            k in proof["records"]
            and proof["project"] == actual
            and proof["status"] == "PASS",
            k,
        )
        require(
            proof["proof"] == r["implementation_plan"]["native"]
            and sha(root / proof["proof"].split("#")[0]) == proof["proof_sha256"],
            k,
        )
        require(len(code) == 1, k)
        name = next(iter(code))
        edit = r["scenario"] == "edit"
        base = (student if edit else seed)["files"][name].encode()
        check_diff(base, code[name].encode(), a["diff"], edit)
        if edit:
            if r["format"] == "terraform":
                address = b["constraints"]["output"]["resource"]
                expected = (
                    base + f'\noutput "infra_id" {{ value = {address}.id }}\n'.encode()
                )
            else:
                require(base.count(b"    Properties:\n") == 1, k)
                expected = base.replace(
                    b"    Properties:\n",
                    b"    Properties:\n      Description: Managed by Platform\n",
                )
            require(code[name].encode() == expected, k)


def audit_payload(out):
    first = out / "first-review"
    root = out / "revised-payload"
    for folder, pin in ((first, FIRST), (root, REVISED)):
        require(sha(folder / "manifest.json") == pin, folder)
        rev.load_sealed(folder)
    u.verify_export(first)
    meta = root / "metadata"
    cfg = read(meta / "revision-run.json")["profile"]
    require(
        u.output_root(cfg)[2] == out and read(meta / "checklist.json") == u.CHECKLIST,
        "profile",
    )
    seeds, _, native = u.inspect_pilot(cfg)
    require(native == read(meta / "native-audit.json"), "proof audit")
    records = rev.verify_bound(root)
    assignments = read(meta / "assignments.json")
    check_assignments(assignments, records)
    before, lines = raw_lines(first / "metadata/records.jsonl")
    original, _ = raw_lines(first / "metadata/source-alignment.jsonl")
    _, review_hash = raw_lines(first / "metadata/case-review.jsonl", "record_id")
    changes, _ = raw_lines(meta / "repair-instructions.jsonl")
    ledger, _ = raw_lines(meta / "repair-ledger.jsonl")
    alignment, ah = raw_lines(meta / "source-alignment.jsonl")
    _, rh = raw_lines(meta / "records.jsonl")
    context = u.keyed(read(meta / "source-context-audit.json"), "source")
    require(
        before.keys() == records.keys() == alignment.keys() == ledger.keys()
        and changes.keys() <= records.keys(),
        "coverage",
    )
    require(
        context.keys() == {r["source"] for r in records.values()}, "source coverage"
    )
    for s, c in context.items():
        prov = root / "provenance" / s
        require(
            tree(prov) == c["provenance"] and read(prov / "seed.json") == seeds[s], s
        )
        for name, text in seeds[s]["files"].items():
            require((prov / name).read_bytes() == text.encode(), s)
        if seeds[s].get("source_request"):
            require(
                sha(prov / "request.txt") == sha(Path(cfg["bank"]) / f"input/{s}.txt"),
                s,
            )
    for k, r in records.items():
        entry = ledger[k]
        require(
            entry["before"] == rev.bind(first, before[k], lines[k])
            and entry["after"] == rev.bind(root, r, rh[k]),
            k,
        )
        require(
            entry["reasons"] == changes.get(k, {}).get("reason", [])
            and (entry["disposition"] == "APPLIED") == (k in changes),
            k,
        )
        require(
            r["first_review_sha256"] == review_hash[k]
            and r["alignment_sha256"] == ah[k],
            k,
        )
        for field in (
            "input_sha256",
            "attachment_sha256",
            "reference_code_hashes",
            "original",
        ):
            require(entry["before"][field] == entry["after"][field], (k, field))
        expected = rev.apply_instruction(before[k], original[k], changes.get(k))
        require(
            dump(expected) == dump((r["gold"], r["implementation_plan"], alignment[k])),
            k,
        )
        check_row(root, r, alignment[k], seeds[r["source"]], native)
    for task in TASKS:
        data, h = raw_lines(root / f"views/pending/{task}.jsonl")
        require(
            h
            == {
                k: r["task_view_hashes"][task]
                for k, r in records.items()
                if task in r["task_view_hashes"]
            },
            task,
        )
        for k, v in data.items():
            u.validate_view(records[k], task, v)
            # Python equality alone would accept True for 1 in an embedded BP.
            if task != TASKS[1]:
                gold = v["target"] if task == TASKS[0] else v["input"]["blueprint"]
                require(dump(gold) == dump(records[k]["gold"]), (task, k))
        for split in ("train", "validation", "test"):
            require((root / f"views/{split}/{task}.jsonl").read_bytes() == b"", split)
    return records, ledger, assignments


def verify_decision(v, binding, worker, pin):
    k = binding["id"]
    require(
        v["record_id"] == k
        and v["reviewer"] == "/root/" + worker
        and v["review_context"],
        k,
    )
    require(
        v["agent_authored"] is True
        and v["human_review"] is False
        and v["review_run"] == RUN,
        k,
    )
    require(v["payload_manifest_sha256"] == pin, k)
    for src, dst in (
        ("record_sha256", "record_line_sha256"),
        ("alignment_sha256", "alignment_line_sha256"),
        ("revision", "record_revision"),
    ):
        require(binding[src] == v[dst], (k, dst))
    for field in (
        "attachment_sha256",
        "plan_sha256",
        "input_sha256",
        "blueprint_sha256",
        "reference_code_hashes",
    ):
        require(binding[field] == v[field], (k, field))
    require(
        {t: h for t, h in v["task_view_hashes"].items() if h is not None}
        == binding["task_view_hashes"],
        k,
    )
    for task in TASKS:
        expected_hash = binding["task_view_hashes"].get(task)
        task_result = v["task_verdicts"][task]
        available = (
            "AVAILABLE"
            if expected_hash
            else (
                "NOT_APPLICABLE"
                if task_result["status"] == "NOT_APPLICABLE"
                else "WITHHELD"
            )
        )
        require(
            task_result.get("sha256", expected_hash) == expected_hash
            and v["task_availability"][task] == available,
            (k, task),
        )
    checks = u.keyed(v["checks"], "check_id")
    expected = {
        c["id"]
        for c in u.CHECKLIST["checks"]
        if c["scope"] in ("source", "record", "generation", "task_view")
    }
    require(expected <= checks.keys(), (k, expected - checks.keys()))
    if v["verdict"] == "PASS":
        for key in expected - {"SRC02", "SRC04"}:
            # A missing project blocks writer approval even for a sound intake.
            if checks[key]["status"] == "PENDING":
                require(
                    key in {"C02", "C03", "C05", "C06"}
                    and v["task_availability"][TASKS[1]] == "WITHHELD",
                    (k, key),
                )
        require(
            not v["issues"] and all(c["status"] != "FAIL" for c in checks.values()), k
        )
        for task in binding["task_view_hashes"]:
            require(v["task_verdicts"][task]["status"] == "PASS", (k, task))
    for issue in v["issues"]:
        require(issue.get("required_fix") or issue.get("repair"), k)


def decisions(folder, root, records, ledger, assignments):
    reviews = {}
    hashes = {}
    for worker, ids in assignments.items():
        path = folder / f"{worker}.jsonl"
        u.verified_reviews(folder, worker, ids, records, root)
        data, h = raw_lines(path, "record_id")
        for k, v in data.items():
            verify_decision(v, ledger[k]["after"], worker, REVISED)
            reviews[k] = v
            hashes[k] = h[k]
    require(reviews.keys() == records.keys(), "review coverage")
    return reviews, hashes


def duplicate_report(root, records):
    s = read(root / "metadata/split-audit.json")
    groups = s["groups"]
    pairs = read(root / "metadata/source-similarity.json")
    require(
        all(r["split_group"] == groups[r["source"]] for r in records.values()),
        "source descendants",
    )
    require(len(pairs) == len(groups) * (len(groups) - 1) // 2, "pair coverage")
    signals = [
        x
        for x in pairs
        if (x["same_repo"] or x["same_family"] or x["same_fingerprint"])
        and groups[x["left"]] != groups[x["right"]]
    ]
    # Conservative review queue only. No split assignment or independence claim.
    conservative = rev.groups(
        records,
        s["links"][:]
        + [
            dict(
                sources=[x["left"], x["right"]],
                reason="Review shared graph family, repository or exact fingerprint before separating.",
            )
            for x in signals
        ],
    )
    duplicates = {}
    for kind in ("reference_code", "catalog", "student"):
        seen = {}
        for k, r in records.items():
            if r[kind]:
                seen.setdefault(digest(dump(r[kind])), []).append(k)
        duplicates[kind] = {h: ids for h, ids in seen.items() if len(ids) > 1}
    return dict(
        provisional=s,
        source_pairs=len(pairs),
        cross_group_signals=signals,
        conservative_hold_together=conservative,
        exact_duplicates=duplicates,
        verified_independent_groups=0,
        assigned_splits=0,
        status="PENDING",
        limits="Pairwise source token similarity and exact comparisons within this batch only. External near duplicates, family overlap, exposure and cross-format equivalence remain open.",
    )


def summarize(records, ledger, reviews, root):
    rr = list(records.values())
    tasks = {
        t: Counter(v["task_verdicts"][t]["status"] for v in reviews.values())
        for t in TASKS
    }
    native = read(root / "metadata/native-audit.json")
    return dict(
        status="PARTIAL_PRIVATE_REVIEW",
        candidates=len(rr),
        reviewed=len(reviews),
        semantic_verdicts=Counter(v["verdict"] for v in reviews.values()),
        task_verdicts=tasks,
        serialized_views={
            t: sum(t in r["task_view_hashes"] for r in rr) for t in TASKS
        },
        ready=sum(r["ready"] for r in rr),
        blocked=sum(bool(r["gold"]["questions"]) for r in rr),
        inspect=sum(r["gold"]["intent"] == "inspect" for r in rr),
        ready_without_code=sum(r["ready"] and not r["reference_code"] for r in rr),
        target_code_rows=native["rows"],
        distinct_proofs=native["distinct"],
        native_reruns=0,
        pilot_repairs=sum(x["disposition"] == "APPLIED" for x in ledger.values()),
        sources=len({r["source"] for r in rr}),
        source_rights=Counter(
            x["rights"] for x in read(root / "metadata/source-context-audit.json")
        ),
        additional_source_references=Counter(
            x["status"] for x in csv_rows(root / "source-references.csv")
        ),
        coverage={
            f: Counter(r[f] for r in rr)
            for f in (
                "format",
                "language",
                "scenario",
                "resource",
                "entry_point",
                "origin",
            )
        },
        accepted=0,
        assigned_splits=0,
        verified_independent_groups=0,
        training_ready=False,
        formal_benchmark_allowed=False,
        release_status="PENDING",
        human_review=False,
        agent_authored=True,
        model_selected=False,
        uploaded=False,
    )


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def checklist(reviews):
    special = {
        "SRC02": (
            "PENDING",
            "32 Terraform sources have dataset declarations only. The two templates retain a pinned grant.",
            "metadata/source-context-audit.json",
        ),
        "SRC04": (
            "PENDING",
            "Registry exclusions retained. External near-duplicate analysis is incomplete.",
            "provenance/collection-evidence/benchmark-exclusions.json",
        ),
        "R01": (
            "PASS",
            "Every ID and all three directions have decisions including reasons for unavailable views.",
            "metadata/task-verdicts.jsonl",
        ),
        "R02": (
            "PASS",
            "Replayed repair instructions and compared raw hashes, source, attachments and code against the prior revision.",
            "metadata/repair-ledger.jsonl",
        ),
        "R03": (
            "PASS",
            "Fresh independent agent contexts checked the exact sealed revision and serialized views. See individual outcomes.",
            "metadata/final-double-check.json",
        ),
        "R04": (
            "PASS",
            "No human gold. Pending writers and inapplicable inspect tasks remain distinct.",
            "metadata/case-review.jsonl",
        ),
        "D01": (
            "PENDING",
            "Provisional groups require family, graph and cross-format review.",
            "metadata/duplicate-report.json",
        ),
        "D02": (
            "PENDING",
            "No splits assigned. The empty formal views cannot demonstrate split independence.",
            "metadata/split-audit.json",
        ),
        "D03": (
            "PENDING",
            "Both preview exposures and all three exclusions retained. Frozen membership is unverified.",
            "metadata/split-audit.json",
        ),
        "D04": (
            "PENDING",
            "Unsplit matrix only. Four CloudFormation rows and a single entry point leave major gaps.",
            "coverage-matrix.csv",
        ),
        "D05": (
            "PASS",
            "Zero audited independent groups. Provisional source labels cannot support uncertainty estimates.",
            "metadata/duplicate-report.json",
        ),
        "F01": (
            "PENDING",
            "No freeze. Only a private inspection packet is sealed.",
            "metadata/content-manifest.json",
        ),
        "F02": (
            "PENDING",
            "Local packet only. Private publication has not run.",
            "metadata/content-manifest.json",
        ),
        "F03": (
            "PENDING",
            "No published version or download verification.",
            "README.md",
        ),
        "F04": (
            "PASS",
            "Card distinguishes semantic decisions, writer availability and global acceptance.",
            "README.md",
        ),
    }
    out = []
    for c in u.CHECKLIST["checks"]:
        key = c["id"]
        counts = Counter(
            x["status"]
            for v in reviews.values()
            for x in v["checks"]
            if x["check_id"] == key
        )
        if key in special:
            status, reason, path = special[key]
        else:
            require(sum(counts.values()) == len(reviews), key)
            status = next(
                x for x in ("FAIL", "PENDING", "PASS", "NOT_APPLICABLE") if counts[x]
            )
            reason = (
                "Per-case results "
                + dump(counts)
                + ". Reasons and evidence are indexed by record_id and check_id."
            )
            path = "metadata/case-review.jsonl"
        out.append(
            dict(
                check_id=key,
                status=status,
                applicable=status != "NOT_APPLICABLE",
                reason=reason,
                evidence=[path],
                review_counts=counts,
            )
        )
    return out


def runtime(folder, assignments):
    docs = [
        u.REPO / "docs/data" / f"dataset-{n}-v1.md"
        for n in ("verifier-task", "agent-handoff")
    ]
    scripts = [
        u.HERE / f
        for f in (
            "native.py",
            "revision.py",
            "review_run.py",
            "final_review.py",
            "repair_b01.py",
        )
    ]
    scripts.extend(
        [u.BASE / "blueprint_data.py", u.BASE / "dataset-quality-checklist-v1.json"]
    )
    return dict(
        run=RUN,
        coordinator="/root",
        workers={
            w: dict(
                context="/root/" + w,
                assigned=len(ids),
                sha256=sha(folder / f"{w}.jsonl"),
            )
            for w, ids in assignments.items()
        },
        agent_authored=True,
        human_review=False,
        model="Codex GPT-6",
        exact_revision=None,
        token_usage=None,
        external_teacher_api_calls=0,
        external_teacher_api_retries=0,
        native_reruns=0,
        budget_seconds=3600,
        started=read(folder / "progress.json")["started"],
        assembled=datetime.now(UTC).isoformat(),
        source_commit=rev.commit(),
        base_commit=BASE,
        python=platform.python_version(),
        interpreter_sha256=sha(Path(sys.executable)),
        packages={
            p: version(p)
            for p in (
                "jsonpatch",
                "jsonpointer",
                "python-hcl2",
                "PyYAML",
                "jsonschema",
                "cfn-lint",
            )
        },
        source_sha256={str(f.relative_to(u.REPO)): sha(f) for f in docs + scripts},
        first_manifest_sha256=FIRST,
        payload_manifest_sha256=REVISED,
        review_context=read(folder / "review-context.json"),
        limits="Direct agent review. Model revision, token accounting and internal call logs unavailable. The task briefs, assignments, exact worker decisions and tool hashes are retained.",
    )


def write_decisions(packet, records, ledger, reviews, hashes, assignments, report):
    meta = packet / "metadata"
    bindings = {}
    index = []
    repairs = []
    tasks = []
    coverage = []
    alignment, _ = raw_lines(meta / "source-alignment.jsonl")
    for k, r in sorted(records.items()):
        v = reviews[k]
        entry = ledger[k]
        binding = entry["after"]
        write(packet / r["review"], v)
        decisions = v["task_verdicts"]
        statuses = {}
        for t in TASKS:
            h = binding["task_view_hashes"].get(t)
            status = decisions[t]["status"]
            available = (
                "AVAILABLE"
                if h
                else ("NOT_APPLICABLE" if r["scenario"] == "inspect" else "WITHHELD")
            )
            statuses[t] = status if h else available
            tasks.append(
                dict(
                    record_id=k,
                    task=t,
                    availability=available,
                    status=status,
                    reason=decisions[t]["reason"],
                    view_sha256=h,
                    worker_line_sha256=hashes[k],
                )
            )
        bindings[k] = {
            **binding,
            "reviewer": v["reviewer"],
            "review_context": v["review_context"],
            "worker_line_sha256": hashes[k],
            "review_sha256": sha(packet / r["review"]),
            "case_line_sha256": digest(dump(v)),
            "verdict": v["verdict"],
            "tasks": decisions,
            "native_binding": r["native_binding"],
        }
        fields = {
            f: r[f]
            for f in (
                "id",
                "source",
                "format",
                "language",
                "scenario",
                "entry_point",
                "origin",
                "family",
                "split_group",
                "split",
                "resource",
                "ready",
                "input",
                "blueprint",
                "code",
                "plan",
                "review",
            )
        }
        fields.update(
            review_status=v["verdict"],
            accepted=False,
            training_ready=False,
            **statuses,
            native=(
                "PASS"
                if r["reference_code"]
                else ("NOT_RUN" if r["ready"] else "NOT_APPLICABLE")
            ),
            repair=entry["disposition"],
            reviewer=v["reviewer"],
            source_file=f'provenance/{r["source"]}/seed.json',
            input_text=(packet / f"input/{k}.txt").read_text(),
        )
        index.append(fields)
        coverage.append(
            {
                f: fields[f]
                for f in (
                    "id",
                    "source",
                    "format",
                    "language",
                    "scenario",
                    "entry_point",
                    "resource",
                    "ready",
                    "split",
                    "split_group",
                    "review_status",
                )
            }
            | dict(
                architecture=alignment[k]
                .get("agent_audit", {})
                .get("architecture", r["resource"]),
                target=(
                    "code"
                    if r["reference_code"]
                    else (
                        "withheld"
                        if r["ready"]
                        else (
                            "inspect" if r["scenario"] == "inspect" else "clarification"
                        )
                    )
                ),
            )
        )
        repairs.append(
            dict(
                id=k,
                prior_issues=len(entry["prior_issues"]),
                change=entry["disposition"],
                reasons=" | ".join(entry["reasons"]),
                semantic_verdict=v["verdict"],
                open_findings=len(v["issues"]),
                writer_status=statuses[TASKS[1]],
                review=r["review"],
            )
        )
    table(packet / "index.csv", index)
    table(packet / "coverage-matrix.csv", coverage)
    table(packet / "review-status.csv", repairs)
    jsonl(meta / "case-review.jsonl", [reviews[k] for k in sorted(reviews)])
    jsonl(meta / "task-verdicts.jsonl", tasks)
    complete = all(v["verdict"] == "PASS" for v in reviews.values())
    write(
        meta / "final-double-check.json",
        dict(
            status="PASS" if complete else "WITHHELD",
            scope="Semantic review of available content only. Global gates and missing writer targets remain pending.",
            review_run=RUN,
            expected_records=len(records),
            reviewed=len(reviews),
            assignments=assignments,
            human_review=False,
            agent_authored=True,
            training_ready=False,
            formal_benchmark_allowed=False,
            payload_manifest_sha256=REVISED,
            first_manifest_sha256=FIRST,
            case_review_sha256=sha(meta / "case-review.jsonl"),
            task_verdicts_sha256=sha(meta / "task-verdicts.jsonl"),
            construction_recheck_sha256=sha(
                meta / "construction-recheck-manifest.json"
            ),
            hash_rule="SHA-256 over raw JSONL line bytes excluding LF. Other files include all bytes. Changed payloads require fresh decisions.",
            records=bindings,
        ),
    )
    issues = [
        dict(record_id=k, issue=x) for k, v in reviews.items() for x in v["issues"]
    ]
    write(
        meta / "repair-open-issues.json",
        dict(
            historic_issue_count=sum(len(e["prior_issues"]) for e in ledger.values()),
            repaired_rows=report["pilot_repairs"],
            by_reason=Counter(
                reason for e in ledger.values() for reason in e["reasons"]
            ),
            repaired_ids=[k for k, e in ledger.items() if e["reasons"]],
            ledger_sha256=sha(meta / "repair-ledger.jsonl"),
            code_diff_replays=report["target_code_rows"],
            full_baseline_verifications=report["coverage"]["scenario"]["edit"],
            corroborated_notes=read(meta / "construction-recheck-manifest.json")[
                "review_context"
            ]["source_review_notes"],
            findings=issues,
            withheld_writers=[
                x["id"] for x in repairs if x["writer_status"] == "WITHHELD"
            ],
            pending_gates=[
                c for c in report["checks"] if c["status"] in ("PENDING", "FAIL")
            ],
            blocked_dialogues="For the augmented missing, conflict and proposal cases the raw source fragment has no requested ID output. This is a dialogue addition. No target project is expected until the output name is settled. See G02 per case.",
            source_dispositions="See source-references.csv for fragment-level quarantine and required fixes. These are separate from review of intake and clarification.",
        ),
    )


def write_report(packet, report):
    m = packet / "metadata"
    write(m / "dataset-audit.json", report)
    data = report["semantic_verdicts"]
    gate_lines = "\n".join(
        f'| {c["check_id"]} | {c["status"]} | {c["reason"]} |' for c in report["checks"]
    )
    summary = f"""# AWS IaC paired review F01

Private review only. **{report["reviewed"]} cases reviewed, {data["PASS"]} passed for the available semantic scope, {data["FAIL"]} failed, {data["PENDING"]} pending. Zero fully accepted.** No frozen splits. Both `training_ready` and `formal_benchmark_allowed` are false.

The 78-seed source bank contributed 34 sources to this batch. Its 112 Terraform and 4 CloudFormation cases include 58 English and 58 Vietnamese inputs. All are conversation examples. The catalog projection is bound in each record. The four CloudFormation cases are synthetic edits and inspections of two related templates. Upstream requests can be synthetic. These are agent reviews without human adjudication.

| Task | Serialized | PASS | FAIL | PENDING | N/A |
| --- | ---: | ---: | ---: | ---: | ---: |
"""
    for t, x in report["task_verdicts"].items():
        summary += f'| {t} | {report["serialized_views"][t]} | {x["PASS"]} | {x["FAIL"]} | {x["PENDING"]} | {x["NOT_APPLICABLE"]} |\n'
    summary += """
The 42 code targets include ten scoped edits. Each of 44 blocked dialogues retains its questions with empty writer files. The other 28 ready cases support intake only. No approved code exists for them. Their 56 writer decisions remain pending. Two inspect-only cases account for four inapplicable decisions. Gold blueprint input is confined to its dedicated writer direction. A predicted-blueprint pipeline has never been evaluated here.

## Reading the packet

Start with [index.csv](index.csv), [blueprint_summary.csv](blueprint_summary.csv) and [review-status.csv](review-status.csv). Paths are relative to this folder. Each review links to the same ID as the student input, gold, optional plan and code. See [coverage-matrix.csv](coverage-matrix.csv) for each combination. Architecture labels and resource combinations are descriptive only. The current decisions are in `review/`, `metadata/case-review.jsonl`, `metadata/task-verdicts.jsonl` and `metadata/final-double-check.json`. Embedded status fields in sealed records, alignment, source audits and historical files describe their earlier stages.

Use only the designated student inputs for inspection. Source fragments, references, proofs, reviews and lineage are privileged. The candidate views stay under `views/pending/`. The formal split files are empty. Never infer a user requirement from a hidden implementation choice.

## Evidence and gaps

The repair ledger records 51 changed rows with unchanged source, student and code bytes. The original 32 source-to-target diffs and ten attachment edits replayed exactly. The 18 distinct static proofs cover 42 target rows. The initial 16 failures and two successes are preserved separately from the matching successful logs. No new native runs or deployment occurred. Static validation does not establish deployability.

The 24 additional original references include six quarantined and 18 withheld fragments. See [source-references.csv](source-references.csv). None is an approved code target. The audit keeps 32 Terraform source grants pending and retains the two template grants. Source exclusions and external near-duplicate checks remain incomplete. Keep both preview families out of untouched tests.

There are 31 provisional groups and zero audited independent split groups. A shared CloudWatch family crosses two provisional groups. The duplicate report proposes holding them together pending review. The proposed goals of 1,000 accepted cases, 50 independent groups and eight audited architecture categories remain unverified. There is no basis for group uncertainty estimates. No publication, download verification, model selection, benchmark or training took place.
"""
    write(packet / "README.md", summary)
    write(
        m / "dataset-audit.md",
        summary.replace("](", "](../")
        + "\n## Checklist\n\n| ID | Result | Evidence summary |\n| --- | --- | --- |\n"
        + gate_lines
        + "\n",
    )


def check_packet(packet):
    meta = packet / "metadata"
    files = tree(packet)
    require(
        files
        == {
            **read(meta / "content-manifest.json"),
            "metadata/content-manifest.json": sha(meta / "content-manifest.json"),
        },
        "packet manifest",
    )
    require(
        sha(meta / "history/payload-manifest.json") == REVISED
        and sha(meta / "history/first-manifest.json") == FIRST,
        "snapshot pins",
    )
    for name, h in read(meta / "history/payload-manifest.json").items():
        path = (
            "metadata/history/pending-final-double-check.json"
            if name == "metadata/final-double-check.json"
            else name
        )
        require(files[path] == h, path)
    records = rev.verify_bound(packet)
    assignments = read(meta / "assignments.json")
    check_assignments(assignments, records)
    ledger, _ = raw_lines(meta / "repair-ledger.jsonl")
    decisions_by_id, worker_hashes = decisions(
        meta / "workers", packet, records, ledger, assignments
    )
    reviews, h = raw_lines(meta / "case-review.jsonl", "record_id")
    run = read(meta / "construction-recheck-manifest.json")
    for worker in assignments:
        require(
            sha(meta / f"workers/{worker}.jsonl")
            == run["workers"][worker]["sha256"]
            == run["review_context"]["worker_hashes"][worker],
            worker,
        )
    require(dump(decisions_by_id) == dump(reviews), "worker round trip")
    final = read(meta / "final-double-check.json")
    require(
        final["payload_manifest_sha256"] == REVISED
        and final["records"].keys() == records.keys(),
        "final completeness",
    )
    for field, path in (
        ("case_review", "case-review.jsonl"),
        ("task_verdicts", "task-verdicts.jsonl"),
        ("construction_recheck", "construction-recheck-manifest.json"),
    ):
        require(final[field + "_sha256"] == sha(meta / path), field)
    for row in csv_rows(packet / "blueprint_summary.csv"):
        r = records[row["id"]]
        b = r["gold"]
        for name in (
            "resources",
            "observed_resources",
            "conflicts",
            "proposals",
            "questions",
            "evidence",
        ):
            field = "observed" if name == "observed_resources" else name
            require(row[field] == str(len(b[name])), (r["id"], field))
        require(
            row["blueprint"] == r["blueprint"]
            and row["ready"] == str(b["ready"])
            and row["intent"] == b["intent"],
            r["id"],
        )
    for csv_name in ("index", "review-status", "coverage-matrix", "blueprint_summary"):
        rows = u.keyed(csv_rows(packet / (csv_name + ".csv")))
        require(rows.keys() == records.keys(), csv_name)
    idx = u.keyed(csv_rows(packet / "index.csv"))
    tasks = [
        json.loads(x) for x in (meta / "task-verdicts.jsonl").read_bytes().splitlines()
    ]
    lookup = {(x["record_id"], x["task"]): x for x in tasks}
    require(len(lookup) == len(tasks) == len(records) * len(TASKS), "task completeness")
    for k, r in records.items():
        v = reviews[k]
        pin = final["records"][k]
        require(all(pin[f] == value for f, value in ledger[k]["after"].items()), k)
        require(
            pin["case_line_sha256"] == h[k]
            and pin["worker_line_sha256"] == worker_hashes[k],
            k,
        )
        require(
            read(packet / r["review"]) == v
            and sha(packet / r["review"]) == pin["review_sha256"],
            k,
        )
        require(
            pin["tasks"] == v["task_verdicts"]
            and pin["verdict"] == v["verdict"] == idx[k]["review_status"],
            k,
        )
        require(idx[k]["input_text"] == (packet / f"input/{k}.txt").read_text(), k)
        for f in ("input", "blueprint", "code", "plan", "review", "source_file"):
            path = idx[k][f]
            require(f == "source_file" or path == r[f], (k, f))
            if path:
                require(
                    (packet / path).resolve().is_relative_to(packet.resolve())
                    and (packet / path).exists(),
                    path,
                )
        for t, d in v["task_verdicts"].items():
            require(
                idx[k][t]
                == (
                    d["status"]
                    if t in r["task_view_hashes"]
                    else v["task_availability"][t]
                ),
                (k, t),
            )
            task = lookup[k, t]
            require(
                task["view_sha256"] == r["task_view_hashes"].get(t)
                and task["worker_line_sha256"] == worker_hashes[k],
                (k, t),
            )
            require(
                task["status"] == d["status"]
                and task["reason"] == d["reason"]
                and task["availability"] == v["task_availability"][t],
                (k, t),
            )
    report = read(meta / "dataset-audit.json")
    expected = summarize(records, ledger, reviews, packet)
    require(
        all(report[f] == x for f, x in expected.items())
        and report["checks"] == checklist(reviews),
        "counts and gates",
    )
    return files


def safe_content(packet):
    secret = re.compile(
        rb"(?i)(?:A(?:KI|SI)A[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|aws_secret_access_key\s*=\s*[\"'][^\"']{30,}|Bearer [a-z0-9_.-]{25,})"
    )
    for path in packet.rglob("*"):
        require(not path.is_symlink() and not path.name.startswith("."), path)
        if path.is_file():
            require(
                path.suffix
                in {".json", ".jsonl", ".csv", ".txt", ".md", ".yaml", ".tf"}
                and not secret.search(path.read_bytes()),
                path,
            )


def verify_archive(archive, files):
    with ZipFile(archive) as z:
        require(
            len(z.namelist()) == len(files) and z.testzip() is None,
            "archive count and CRC",
        )
        for name, h in files.items():
            require(digest(z.read(PACKET + "/" + name)) == h, name)


def build(out, stage):
    records, ledger, assignments = audit_payload(out)
    folder = out / RUN
    root = out / "revised-payload"
    reviews, h = decisions(folder, root, records, ledger, assignments)
    require(
        all(v["verdict"] == "PASS" for v in reviews.values()),
        "unresolved content requires separate revision or withholding",
    )
    packet = stage / PACKET
    meta = packet / "metadata"
    for name in read(root / "manifest.json"):
        path = (
            meta / "history/pending-final-double-check.json"
            if name == "metadata/final-double-check.json"
            else packet / name
        )
        write(path, (root / name).read_bytes())
    write(meta / "history/payload-manifest.json", (root / "manifest.json").read_bytes())
    write(
        meta / "history/first-manifest.json",
        (out / "first-review/manifest.json").read_bytes(),
    )
    for w in assignments:
        write(meta / f"workers/{w}.jsonl", (folder / f"{w}.jsonl").read_bytes())
    run = runtime(folder, assignments)
    require(
        run["review_context"]["worker_hashes"]
        == {w: sha(meta / f"workers/{w}.jsonl") for w in assignments},
        "reviewer shard hashes",
    )
    write(meta / "construction-recheck-manifest.json", run)
    write(meta / "duplicate-report.json", duplicate_report(root, records))
    report = summarize(records, ledger, reviews, root)
    report.update(
        checks=checklist(reviews),
        source_commit=run["source_commit"],
        payload_manifest_sha256=REVISED,
        gate_counts=Counter(c["status"] for c in checklist(reviews)),
        semantic_scope="Available views and payloads only. Ready rows without targets have pending writers.",
    )
    write_decisions(packet, records, ledger, reviews, h, assignments, report)
    write_report(packet, report)
    safe_content(packet)
    write(meta / "content-manifest.json", tree(packet))
    files = check_packet(packet)
    archive = stage / (PACKET + ".zip")
    with ZipFile(archive, "x", ZIP_DEFLATED) as z:
        for name in files:
            z.write(packet / name, PACKET + "/" + name)
    verify_archive(archive, files)
    for path in (root, out / "first-review"):
        rev.load_sealed(path)
    return dict(
        archive=archive.name,
        archive_sha256=sha(archive),
        archive_bytes=archive.stat().st_size,
        content_manifest_sha256=sha(meta / "content-manifest.json"),
        files=len(files),
        final_double_check_sha256=sha(meta / "final-double-check.json"),
        case_review_sha256=sha(meta / "case-review.jsonl"),
        **{k: v for k, v in report.items() if k != "checks"},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "export", "verify"])
    parser.add_argument("--review-root", type=Path, required=True)
    args = parser.parse_args()
    out = args.review_root.resolve(strict=True)
    folder = out / RUN
    require(
        not folder.is_symlink()
        and not out.is_relative_to(u.REPO)
        and not sys.flags.optimize,
        out,
    )
    if args.action == "verify":
        result = read(folder / "packet-result.json")
        require(
            sha(folder / (PACKET + ".zip")) == result["archive_sha256"]
            and sha(folder / PACKET / "metadata/content-manifest.json")
            == result["content_manifest_sha256"],
            "export receipts",
        )
        files = check_packet(folder / PACKET)
        verify_archive(folder / (PACKET + ".zip"), files)
        print(dump(dict(verified_files=len(files))))
        return
    if args.action == "check":
        records, ledger, assignments = audit_payload(out)
        reviews, _ = decisions(
            folder, out / "revised-payload", records, ledger, assignments
        )
        print(dump(summarize(records, ledger, reviews, out / "revised-payload")))
        return
    require(
        not subprocess.check_output(["git", "status", "--porcelain"], cwd=u.REPO),
        "commit review tooling first",
    )
    with TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp)
        result = build(out, stage)
        write(stage / "packet-result.json", result)
        for p in stage.iterdir():
            require(not (folder / p.name).exists(), p.name)
        for p in stage.iterdir():
            p.rename(folder / p.name)
        print(dump(result))


if __name__ == "__main__":
    main()
