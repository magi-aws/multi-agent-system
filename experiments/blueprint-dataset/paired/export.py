"""Build a new pending snapshot. Never write training splits."""

import csv, difflib, json, shutil, subprocess, re, itertools
from collections import Counter, defaultdict
from pathlib import Path
from annotate import annotate
from projects import (
    bank,
    job,
    index,
    seeds,
    cases,
    save,
    dump,
    filehash,
    sha,
    manifest,
    bp,
    tools,
)

here = Path(__file__).resolve().parent
checklist = json.loads((here.parent / "dataset-quality-checklist-v1.json").read_text())
tasks = checklist["primary_task_views"]
pending = "PENDING_REVIEW"


def hashes(files):
    return {k: sha(v) for k, v in files.items()}


def tree(d):
    return {
        str(f.relative_to(d)): filehash(f) for f in sorted(d.rglob("*")) if f.is_file()
    }


def lines(items):
    return "".join(dump(x) + "\n" for x in items)


def table(path, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def build(root):
    root.mkdir()
    meta = root / "metadata"
    profile = tools()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    run = dict(
        origin="agent_authored",
        agent="A",
        model="GPT-6 (Codex)",
        model_revision=None,
        run=job.name,
        api_calls=0,
        api_retries=0,
        token_usage=None,
        source_commit=commit,
        profile="VM offline static v1",
        task_sha256=filehash(job / "task.md"),
        schema_sha256=bp.digest(bp.BLUEPRINT_SCHEMA),
        scripts={
            p.name: filehash(p)
            for p in [
                *here.glob("*.py"),
                here.parent / "blueprint_data.py",
                here.parent / "dataset-quality-checklist-v1.json",
            ]
        },
        bank_manifest=filehash(manifest),
        tools=profile,
    )
    save(meta / "construction-recheck-manifest.json", run)
    save(meta / "schema.json", bp.BLUEPRINT_SCHEMA)
    for name in [
        "content-manifest.json",
        "index.csv",
        "source-audit.json",
        "dataset-card.json",
    ]:
        save(root / "provenance" / name, (bank / name).read_text())
    shutil.copytree(
        bank / "collection-evidence", root / "provenance/collection-evidence"
    )
    source_audit = json.loads((bank / "source-audit.json").read_text())
    selected = {index[c[0]]["id"] for c in cases}
    for x in source_audit:
        x["selection"] = "pilot" if x["id"] in selected else "outside pilot"
        if x["id"] == "tf-3932648608500379":
            x["selection"] = (
                "excluded: backend reference does not create requested bucket"
            )
    save(meta / "source-context-audit.json", source_audit)
    records = []
    reviews = []
    alignments = []
    rows = []
    summary = []
    views = defaultdict(list)
    native = Counter()
    quarantine = []
    for i, v, tr, note in cases:
        row = index[i]
        sid = row["id"]
        s = seeds[sid]
        prov = root / "provenance" / sid
        save(prov / "seed.json", s)
        if i < 64:
            shutil.copyfile(bank / row["input_path"], prov / "request.txt")
        for name, raw in s["files"].items():
            save(prov / name, raw)
        p = job / f"native-v2/{i}.json"
        proof = json.loads(p.read_text())
        assert proof["profile"] == profile
        save(meta / "native" / p.name, p.read_text())
        native.update(x["status"] for x in proof["proof"].values())
        for scenario, lang, student, b, files, kind in annotate(i, v, tr, note):
            id = sid + "-" + scenario
            inspect = b["intent"] == "inspect"
            origin = (
                "synthetic_code_only"
                if i >= 64
                else (
                    "original_pair"
                    if scenario == "complete"
                    else (
                        "translation"
                        if scenario == "translation"
                        else (
                            "authored_attachment"
                            if scenario == "edit"
                            else (
                                "augmented_translation"
                                if lang == "vi"
                                else "augmented_pair"
                            )
                        )
                    )
                )
            )
            result = proof["proof"][kind] if files else None
            if files:
                assert hashes(files) == {result["file"]: result["sha256"]}
                if result["status"] != "PASS":
                    quarantine.append(id)
                    save(
                        root / "quarantine" / f"{id}.json",
                        dict(
                            student=student,
                            blueprint=b,
                            files=files,
                            error=result,
                            source=sid,
                        ),
                    )
                    continue
            resource = row["resource_types"]
            group = "pilot:" + resource
            txt = "\n".join(
                t["source_id"] + " " + t["role"] + " " + t["content"]
                for t in student["conversation"]
            )
            for folder, data in [("input", student), ("blueprint", b)]:
                save(root / f"{folder}/{id}.json", data)
            save(
                root / f"input/{id}.txt",
                txt + "\n" + "\n".join(student["file_sources"]),
            )
            for folder, data in [("input", student["files"]), ("code", files)]:
                for name, code in data.items():
                    save(root / folder / id / name, code)
            bindings = dict(
                native_id=s["source_graph"]["resources"][0]["id"],
                inputs=v.split(),
                policy="native labels and unspecified parameter spellings are implementation bindings",
            )
            if i == 50:
                bindings["ami_lookup"] = bp.read_hcl(next(iter(s["files"].values())))[
                    "data"
                ]
            plan = None
            if files:
                plan = dict(
                    files=list(files),
                    bindings=bindings,
                    decisions=[
                        note,
                        (
                            "Retain baseline and add requested field"
                            if student["files"]
                            else (
                                "Expose resource ID as infra_id"
                                if kind == "edit"
                                else "Implement request"
                            )
                        ),
                    ],
                    checks=[
                        "Reparse managed resources",
                        "Verify native proof for file hash",
                    ],
                    native=f"metadata/native/{i}.json#{kind}",
                )
                save(root / f"plan/{id}.json", plan)
            baseline = student["files"] or s["files"]
            diff = (
                "".join(
                    difflib.unified_diff(
                        next(iter(baseline.values())).splitlines(True),
                        next(iter(files.values())).splitlines(True),
                        "baseline",
                        "target",
                    )
                )
                if files
                else None
            )
            alignment = dict(
                id=id,
                source=sid,
                origin=origin,
                reference=hashes(s["files"]),
                attached=hashes(student["files"]),
                target=hashes(files),
                context_flags=row["source_context_flags"],
                scope=s["artifact_scope"],
                analysis=note,
                bindings=bindings,
                unmet_in_reference=(["undeclared variables: " + v] if v else [])
                + (["requested addition absent"] if kind == "edit" else []),
                extra_in_reference={
                    6: ["CIDR override removed"],
                    50: ["legacy provider version replaced"],
                }.get(i, []),
                target_context=(
                    "provider pin and formatting, explicit variable declarations where missing"
                    if i < 64
                    else "preserve parameters, metadata, trust, permissions and outputs"
                ),
                diff=diff,
                disposition=(
                    "inspect only"
                    if inspect
                    else "clarification" if not files else "candidate"
                ),
                review=pending,
            )
            alignments.append(alignment)
            writer = (
                dict(status="ready", files=files)
                if files
                else dict(
                    status="needs_clarification", files={}, questions=b["questions"]
                )
            )
            viewhash = {}
            for t in tasks:
                if inspect and t != tasks[0]:
                    continue
                view = dict(
                    id=id,
                    input=(
                        student
                        if t != tasks[2]
                        else dict(blueprint=b, files=student["files"])
                    ),
                    target=b if t == tasks[0] else writer,
                )
                views[t].append(view)
                viewhash[t] = sha(dump(view))
            review = dict(
                record_id=id,
                record_revision=1,
                input_sha256=filehash(root / f"input/{id}.json"),
                blueprint_sha256=filehash(root / f"blueprint/{id}.json"),
                reference_code_hashes=hashes(files),
                task_view_hashes=viewhash,
                reviewer=None,
                review_run=None,
                review_context=None,
                human_review=False,
                checks=[
                    dict(
                        check_id=x["id"],
                        status="PENDING",
                        applicable=None,
                        reason="Awaiting independent review",
                        evidence=[],
                    )
                    for x in checklist["checks"]
                ],
                verdict=pending,
                issues=[],
                reviewed_at=None,
                task_availability={
                    t: "AVAILABLE" if t in viewhash else "NOT_APPLICABLE" for t in tasks
                },
                reason="inspect only" if inspect else None,
                native=result["status"] if result else "NOT_APPLICABLE",
                training_ready=False,
            )
            reviews.append(review)
            save(root / f"review/{id}.json", review)
            info = dict(
                id=id,
                source=sid,
                repository=row["repository"],
                family=row["family"],
                split_group=group,
                split="pending",
                format=s["source_format"],
                language=lang,
                scenario=scenario,
                origin=origin,
                resource=resource,
                entry_point="conversation",
                ready=b["ready"],
                review_status=pending,
                training_ready=False,
                input=f"input/{id}.json",
                blueprint=f"blueprint/{id}.json",
                plan=f"plan/{id}.json" if plan else "",
                code=f"code/{id}/" if files else "",
                review=f"review/{id}.json",
            )
            rows.append(dict(info, input_text=txt))
            summary.append(
                dict(
                    id=id,
                    intent=b["intent"],
                    resource=resource,
                    ready=b["ready"],
                    questions=len(b["questions"]),
                    observed=len(b["observed_resources"]),
                    region=b["region"],
                )
            )
            records.append(
                dict(
                    info,
                    revision=1,
                    teacher="agent_authored",
                    template=scenario,
                    run=job.name,
                    student=student,
                    gold=b,
                    reference_code=files,
                    implementation_plan=plan,
                    catalog=dict(
                        resources=b["resources"],
                        constraints=b["constraints"],
                        region=b["region"],
                        intent=b["intent"],
                        ready=b["ready"],
                        output_format=b["output_format"],
                    ),
                    alignment_sha256=sha(dump(alignment)),
                    review_sha256=sha(dump(review)),
                    task_view_hashes=viewhash,
                )
            )
        save(
            job / "progress.json",
            dict(phase="materializing", last=sid, candidates=len(records)),
        )
    assert 64 <= len(records) + len(quarantine) <= 128
    table(root / "index.csv", rows)
    table(root / "blueprint_summary.csv", summary)
    for name, data in [
        ("records", records),
        ("source-alignment", alignments),
        ("case-review", reviews),
    ]:
        save(meta / (name + ".jsonl"), lines(data))
    for task in tasks:
        for split in ["pending", "train", "validation", "test"]:
            save(
                root / f"views/{split}/{task}.jsonl",
                lines(views[task]) if split == "pending" else "",
            )
    save(root / "quarantine/index.json", quarantine)
    save(meta / "final-double-check.json", dict(status="NOT_RUN"))
    save(meta / "frozen-manifest.json", dict(status="NOT_FROZEN"))
    report = dict(
        status=pending,
        training_ready=False,
        accepted=0,
        candidates=len(records),
        quarantine=len(quarantine),
        sources=len(selected),
        repositories=len(set(x["repository"] for x in rows)),
        original_pairs=sum(x["origin"] == "original_pair" for x in rows),
        provisional_groups=len(set(x["split_group"] for x in rows)),
        native_distinct=native,
        native_ready=sum(x["ready"] for x in rows),
        views={k: len(v) for k, v in views.items()},
        coverage=Counter(
            "|".join(
                str(x[k])
                for k in [
                    "split",
                    "format",
                    "language",
                    "scenario",
                    "resource",
                    "entry_point",
                    "ready",
                ]
            )
            for x in rows
        ),
        pending=[
            "Agent B review",
            "repair and independent double-check",
            "upstream rights and benchmark near-duplicate audit",
            "architecture expansion and split freeze",
            "local publication and download verification",
        ],
    )
    signatures = {}
    for sid in sorted(selected):
        raw = next(iter(seeds[sid]["files"].values()))
        signatures[sid] = set(re.findall(r"[a-z_]+", raw.lower()))
    comparisons = []
    for left, right in itertools.combinations(signatures, 2):
        a, b = signatures[left], signatures[right]
        comparisons.append(
            dict(
                left=left,
                right=right,
                code_token_jaccard=len(a & b) / len(a | b),
                same_family=seeds[left]["family"] == seeds[right]["family"],
            )
        )
    save(meta / "source-similarity.json", comparisons)
    report["scenario_counts"] = Counter(x["scenario"] for x in rows)
    report["language_counts"] = Counter(x["language"] for x in rows)
    report["format_counts"] = Counter(x["format"] for x in rows)
    report["blocked"] = sum(not x["ready"] and x["scenario"] != "inspect" for x in rows)
    save(meta / "dataset-audit.json", report)
    readme = f"""# Agent A pilot, pending independent review

{len(rows)} candidates, {len(quarantine)} quarantined. No approved training examples.
Use index.csv and views/pending. Only input is student-visible for requirements tasks.
Original upstream requests may be synthetic. Eight Terraform pairs anchor the pilot.
Translations and repeated output-name dialogues share lineage. Two IAM templates are synthetic attachment sources.
Group by resource class conservatively for now. No independent split, cross-format equivalence or statistical coverage claim.
Catalog is a desired-state projection. Conversation state stays in the full blueprint.
Native checks cover static validity only. Deployment inputs, existing backend access, AMI availability and broad IAM permissions require review.
Provider pin, local labels, expression spellings and generated variable names are bindings unless explicitly required.
See source-alignment.jsonl under metadata for candidate changes and provenance for original fragments and rights.
Private review only. Upstream grants and benchmark exclusions need verification before release.
"""
    save(root / "README.md", readme)
    save(meta / "dataset-audit.md", readme)
    save(meta / "content-manifest.json", tree(root))
    return report


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["dataset"]:
        raise SystemExit("Usage: export.py dataset")
    build(job / "dataset")
