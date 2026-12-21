"""Seal fresh pilot reviews in a separate workspace, preserving the live job.

Review notes are authored by actual independent controller agents. This module
only verifies bindings and serializes decisions; it never supplies verdicts.
Run on the VM, where the original pinned provenance/native evidence is present.
"""

import argparse
import shutil
import subprocess
from pathlib import Path

import expansion
import d01_integrate
import d01_packet
import d01_review
import g02_export
import g02_pilot


PINS = {
    "dialog": "3c74848aee4ab52de150ebfe67e1232fee2ad3a942589140e5c1581d08a83644",
    "positive": "6286ab4bf3374ed052ef8136f2c3724cc7c26a421a3ba7be2350342c35431135",
}


def tree_hashes(root):
    return {str(p.relative_to(root)): d01_integrate.h(p) for p in sorted(root.rglob("*")) if p.is_file()} if root.exists() else None


def run(args):
    assert __debug__
    source_work = expansion.WORK
    # Run the original full input verifier before changing only output paths.
    d01_integrate.verify_inputs()
    reviewers = expansion.read(args.reviews / "reviewers.json")
    assert set(reviewers) == set(PINS)
    original = {}
    watched = [source_work / stage / name for stage in ("g02_first", "g02_final") for name in PINS]
    watched += [source_work / stage / (name + "-proofs") for stage in ("g02_first", "g02_final") for name in PINS]
    watched += [source_work / "decisions" / stage for stage in ("g02_first", "g02_final")]
    before = {str(p): tree_hashes(p) for p in watched}
    for name, pin in PINS.items():
        rows, first = g02_export.checked("g02_first", name, pin)
        g02_export.proof_check("g02_first", name, rows)
        reviewer = reviewers[name]
        assert reviewer["reviewed_manifest_sha256"] == pin
        assert d01_integrate.h(args.reviews / name / "notes.json") == reviewer["notes_sha256"]
        assert d01_integrate.h(args.reviews / name / "evidence.json") == reviewer["evidence_sha256"]
        notes = expansion.read(args.reviews / name / "notes.json")
        assert set(notes) == {row["id"] for row in rows}
        for row in rows:
            decision = first[row["id"]]
            assert decision["verdict"] == "PASS"
            assert reviewer["reviewer"] != decision["reviewer"]
            prior_context = decision.get("reviewer_runtime", {}).get("context_id")
            assert prior_context and prior_context != reviewer["runtime_context"]["context_id"]
            note = notes[row["id"]]
            assert not note["issues"]
            assert set(note["views"]) == set(expansion.TASKS)
            assert all(value[0] == "PASS" for value in note["views"].values())
            assert set(note["semantic"]) == set(d01_review.SEMANTIC)
            assert all(value[0] in ("PASS", "NOT_APPLICABLE") for value in note["semantic"].values())
        original[name] = rows

    args.output.mkdir(parents=True, exist_ok=False)
    work = args.output / "work"
    # These unchanged files are read by the original full input/group verifiers.
    for rel in ["assignments.json", "writer/rows.jsonl", "shapes/audit.json"]:
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_work / rel, target)
        assert d01_integrate.h(target) == d01_integrate.h(source_work / rel)
    for name in PINS:
        shutil.copytree(source_work / "g02_first" / name, work / "g02_first" / name)
        for suffix in (".jsonl", ".semantic.jsonl"):
            src = source_work / "decisions/g02_first" / (name + suffix)
            target = work / "decisions/g02_first" / src.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
        proofs = source_work / "g02_first" / (name + "-proofs")
        if proofs.exists():
            shutil.copytree(proofs, work / "g02_first" / proofs.name)

    # Keep all validators and immutable input/provenance paths unchanged. Only
    # stage/decision output roots move; never write the live worker's WORK tree.
    for module in (expansion, d01_integrate, d01_review, g02_export, g02_pilot):
        module.WORK = work
    packets = {}
    for name, pin in PINS.items():
        g02_pilot.final(name, pin)
        final_pin = d01_integrate.h(work / "g02_final" / name / "manifest.json")
        assert final_pin == pin
        assert d01_review.load("g02_final", name, final_pin) == original[name]
        reviewer = reviewers[name]
        d01_review.submit_final("g02_final", name, final_pin, reviewer["reviewer"],
            expansion.read(args.reviews / name / "notes.json"),
            model_label=reviewer["model_label"], runtime_context=reviewer["runtime_context"])
        root = args.output / ("paired-pilot-" + name)
        audit = g02_export.export_batch(root, name, pin, final_pin)
        for filename in ("notes.json", "evidence.json"):
            d01_packet.put(root / "external-review" / filename, (args.reviews / name / filename).read_bytes())
        expansion.save(root / "external-review/reviewer.json", reviewer)
        artifact = d01_packet.seal(root)
        assert audit["outcomes"] == {"PASS": 16}
        assert audit["task_decisions"] == {"PASS": 48}
        packets[name] = dict(audit=audit, **artifact)
    after = {str(p): tree_hashes(p) for p in watched}
    assert before == after, "Live worker stage/decision files changed during handoff"
    report = dict(
        status="SEALED_FRESH_FINAL_REVIEW_PILOT", source_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        packets=packets, records=32, applicable_task_views=96, task_pass=96,
        existing_payloads_unchanged=True, existing_shared_stages_and_decisions_unchanged=True,
        new_native_runs=0, reused_context_bound_native_projects=8, vm_model_calls=0,
        semantic_review_origin="two independently delegated controller contexts",
        reviewer_contexts={name: r["runtime_context"] for name, r in reviewers.items()},
        accepted=0, audited_independent_groups=0, training_ready=False,
        formal_benchmark_allowed=False,
    )
    expansion.save(args.output / "result.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviews", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    import json
    print(json.dumps(run(parser.parse_args()), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
