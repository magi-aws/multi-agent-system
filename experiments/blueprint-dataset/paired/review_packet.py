"""Export repaired candidates for inspection, with historical reviews clearly labelled."""

import argparse
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import review_run as u
from revision import load_sealed, verify_bound


def export(cfg):
    _, _, out = u.output_root(cfg)
    first, revised = out / "first-review", out / "revised-payload"
    for root in (first, revised):
        load_sealed(root)
    u.verify_export(first)
    records = verify_bound(revised)
    historical, _ = u.rows(first / "metadata/case-review.jsonl", "record_id")
    ledger, _ = u.rows(revised / "metadata/repair-ledger.jsonl")
    destination, archive = out / "paired-review", out / "paired-review-b01.zip"
    u.require(not destination.exists() and not archive.exists(), "fresh packet paths")
    prefix = "paired-review/"
    with TemporaryDirectory(prefix="packet-", dir=out) as tmp:
        packet = Path(tmp) / "paired-review"
        staged_archive = Path(tmp) / archive.name
        for name in u.tree(revised):
            u.write(packet / "dataset" / name, (revised / name).read_bytes())
        index, reviews = [], []
        for key, row in records.items():
            old = historical[key]
            notes = old.get("preliminary_review", old)
            review_path = "reviews/" + key + "-first-pass.json"
            u.write(packet / review_path, u.dump(old) + "\n")
            data = {
                name: row[name]
                for name in (
                    "id",
                    "source",
                    "repository",
                    "format",
                    "language",
                    "scenario",
                    "origin",
                    "ready",
                    "split_group",
                )
            }
            data.update(
                review_status="PENDING_FINAL_DOUBLE_CHECK",
                training_ready=False,
                first_pass_verdict=notes["verdict"],
                prior_issue_count=len(notes["issues"]),
                repair=ledger[key]["disposition"],
                native_status="REUSED_MATCHING_PROOF"
                if row["native_binding"]
                else "NO_TARGET_CODE",
                input=prefix + "dataset/" + row["input"],
                blueprint=prefix + "dataset/" + row["blueprint"],
                code=prefix + "dataset/" + row["code"] if row["code"] else "",
                plan=prefix + "dataset/" + row["plan"] if row["plan"] else "",
                historical_review=prefix + review_path,
                requirements_to_blueprint="requirements_to_blueprint"
                in row["task_view_hashes"],
                requirements_to_code="requirements_to_code" in row["task_view_hashes"],
                blueprint_to_code="blueprint_to_code" in row["task_view_hashes"],
            )
            index.append(data)
            reviews.append(
                {
                    "id": key,
                    "first_pass_verdict": notes["verdict"],
                    "prior_issues": len(notes["issues"]),
                    "repair": ledger[key]["disposition"],
                    "repair_reasons": " | ".join(ledger[key]["reasons"]),
                    "final_double_check": "PENDING",
                    "accepted": False,
                }
            )
        u.table(packet / "index.csv", index)
        u.table(packet / "review-status.csv", reviews)
        u.write(
            packet / "blueprint_summary.csv",
            (revised / "blueprint_summary.csv").read_bytes(),
        )
        groups = u.read(revised / "metadata/split-audit.json")
        report = {
            "status": "REPAIRED_CANDIDATES_AWAITING_FINAL_DOUBLE_CHECK",
            "candidates": len(records),
            "accepted": 0,
            "training_ready": False,
            "formal_benchmark_allowed": False,
            "source_count": len({r["source"] for r in records.values()}),
            "formats": dict(Counter(r["format"] for r in records.values())),
            "languages": dict(Counter(r["language"] for r in records.values())),
            "scenarios": dict(Counter(r["scenario"] for r in records.values())),
            "repair_rows": sum(r["disposition"] == "APPLIED" for r in ledger.values()),
            "task_views": {
                task: sum(task in r["task_view_hashes"] for r in records.values())
                for task in u.TASKS
            },
            "ready_rows_without_code": sum(
                r["ready"] and not r["reference_code"] for r in records.values()
            ),
            "target_code_rows": sum(
                bool(r["reference_code"]) for r in records.values()
            ),
            "verified_independent_groups": groups["verified_independent_groups"],
            "assigned_splits": 0,
            "final_double_check": "PENDING",
            "source_commit": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=u.REPO, text=True
            ).strip(),
            "revised_manifest_sha256": u.sha(revised / "manifest.json"),
            "first_review_manifest_sha256": u.sha(first / "manifest.json"),
        }
        u.write(packet / "packet-report.json", report)
        u.write(
            packet / "README.md",
            f"""# AWS blueprint paired candidates — review B01

{len(records)} candidates from {report["source_count"]} sources. **0 accepted**.
All retained candidates require a fresh final semantic double-check after repairs.
`training_ready=false`, `formal_benchmark_allowed=false`; no frozen splits.

Open `index.csv` and `blueprint_summary.csv`. The index paths are relative to the
Kaggle dataset root, where this folder is named `paired-review/`. Each ID links
to student input, blueprint, and target code/plan when available. `review-status.csv`
lists historical findings and applied repairs. Reviews under `reviews/` concern
the **prior** revision; they are not approval of the repaired payload.

The immutable repaired data is under `dataset/`. Its metadata includes source
provenance, native static proofs, before/after repair hashes, and final-review
assignments. Original reference code is privileged teacher context. It must not
be copied into a requirements-only student input. Translations and all variants
must stay in the same source/project group when splits are later assigned.

Ready intake rows without target code are withheld from writer views. They must
not be converted into artificial clarification examples. Blocked create/modify
rows have needs_clarification targets with empty files; inspect-only writers are
not applicable. Task views remain under `dataset/views/pending/`; formal train,
validation and test views are empty. Native validation is static, and no AWS
deployment was run. Native PASS alone does not establish semantic correctness.

This is a partial review packet. Source rights, broader architecture coverage,
more CloudFormation projects, final review, grouped splits and model selection
remain outstanding. No model is selected and no LoRA has been trained.
""",
        )
        for row in index:
            for field in ("input", "blueprint", "code", "plan", "historical_review"):
                if row[field]:
                    u.require(
                        (packet / row[field].removeprefix(prefix)).exists(),
                        (row["id"], field),
                    )
        content = u.tree(packet)
        u.write(packet / "content-manifest.json", content)
        for root in (first, revised):
            load_sealed(root)
        with ZipFile(staged_archive, "x", ZIP_DEFLATED) as z:
            for name in u.tree(packet):
                z.write(packet / name, prefix + name)
        with ZipFile(staged_archive) as z:
            u.require(z.testzip() is None, "zip CRC")
            for name, value in u.tree(packet).items():
                u.require(u.digest(z.read(prefix + name)) == value, name)
        packet.rename(destination)
        staged_archive.rename(archive)
    result = {
        **report,
        "archive": str(archive),
        "archive_sha256": u.sha(archive),
        "archive_bytes": archive.stat().st_size,
        "packet_content_files": len(u.tree(destination)),
    }
    u.write(out / "packet-result.json", result)
    print(u.dump(result))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    export(u.read(parser.parse_args().profile))


if __name__ == "__main__":
    main()
