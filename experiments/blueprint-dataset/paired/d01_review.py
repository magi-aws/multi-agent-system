"""Bind independently authored decisions to the exact snapshot and task views."""

from expansion import (
    WORK,
    BANK,
    TASKS,
    lines,
    read,
    sha,
    encode,
    check_manifest,
    write_lines,
    views,
    adapter,
)
from datetime import datetime, timezone


def load(stage, name, pin):
    root = WORK / stage / name
    check_manifest(root, "manifest.json", pin)
    rows = lines(root / "records.jsonl")
    for r in rows:
        assert r["views"] == views(r) and r["catalog"] == adapter(r["gold"])
        assert sha(encode(read(root / "catalogue.json"))) == r["profile_sha256"]
    return rows


def submit(stage, name, pin, reviewer, notes, *, model_label=None, runtime_context=None):
    """notes keyed by ID. Each value has grounding, alignment, state, views, issues.
    views maps all three task names to [decision,reason]. No generated approvals.
    """
    if model_label is not None:
        assert isinstance(model_label, str) and model_label.strip()
    if runtime_context is not None:
        assert isinstance(runtime_context, dict)
        assert all(isinstance(runtime_context.get(key), str) and runtime_context[key].strip()
            for key in ("context_id", "source"))
    rows = load(stage, name, pin)
    assert set(notes) == {r["id"] for r in rows}
    seeds = {s["id"]: s for s in lines(BANK / "seeds.jsonl")}
    result = []
    for r in rows:
        n = notes[r["id"]]
        assert all(
            isinstance(n[k], str) and len(n[k]) >= 15
            for k in ["grounding", "alignment", "state"]
        )
        assert isinstance(n["issues"], list)
        assert set(n["views"]) == set(TASKS)
        assert sha(encode(seeds[r["source"]])) == r["source_sha256"]
        decisions = {}
        for t in TASKS:
            status, reason = n["views"][t]
            present = t in r["views"]
            assert len(reason) >= 10
            if present:
                assert status in ("PASS", "FAIL", "PENDING")
            else:
                assert status == (
                    "NOT_APPLICABLE" if r["gold"]["intent"] == "inspect" else "PENDING"
                )
            decisions[t] = dict(
                status=status,
                reason=reason,
                serialized=present,
                sha256=sha(encode(r["views"][t])) if present else None,
            )
        available = {v["status"] for v in decisions.values() if v["serialized"]}
        verdict = (
            "FAIL"
            if "FAIL" in available
            else "PENDING" if n["issues"] or "PENDING" in available else "PASS"
        )
        result.append(
            dict(
                record_id=r["id"],
                record_revision=r["revision"],
                record_sha256=sha(encode(r)),
                manifest_sha256=pin,
                input_sha256=sha(encode(r["student"])),
                blueprint_sha256=sha(encode(r["gold"])),
                reference_code_hashes={
                    k: sha(v.encode()) for k, v in r["files"].items()
                },
                source_sha256=r["source_sha256"],
                task_view_hashes={t: v["sha256"] for t, v in decisions.items()},
                reviewer=reviewer,
                review_run="expand-20261220-d01",
                review_context=stage + "/" + name + "/" + reviewer,
                human_review=False,
                model=model_label if model_label is not None else "Codex session default, high reasoning",
                reviewed_at=datetime.now(timezone.utc).isoformat(),
                verdict=verdict,
                issues=n["issues"],
                task_availability=decisions,
                checks=[
                    dict(
                        check_id=k,
                        applicable=True,
                        status=n.get("statuses", {}).get(k, verdict),
                        reason=n[k],
                        evidence=[r["id"] + "#" + p for p in paths],
                    )
                    for k, paths in [
                        ("grounding", ["student", "gold/evidence"]),
                        ("alignment", ["alignment", "source_sha256", "files"]),
                        ("state", ["gold", "views"]),
                    ]
                ],
            )
        )
        if runtime_context is not None:
            result[-1]["reviewer_runtime"] = dict(runtime_context)
    write_lines(WORK / "decisions" / stage / (name + ".jsonl"), result)


# Only human-readable, independently supplied reasons for each semantic check.
# The remaining checks depend on source, proof, serialization or repair verification.
SEMANTIC = "G01 G02 G03 G04 G05 G06 I03 I07 I08 C01 C02 C03 C05".split()


def submit_final(stage, name, pin, reviewer, notes, *, model_label=None, runtime_context=None):
    """Provide normal notes plus semantic={check_id:[status,reason]} on every ID."""
    rows = load(stage, name, pin)
    details = []
    for row in rows:
        n = notes[row["id"]]
        checks = n["semantic"]
        assert set(checks) == set(SEMANTIC)
        for key, (status, reason) in checks.items():
            assert (
                status in ("PASS", "PENDING", "FAIL", "NOT_APPLICABLE")
                and len(reason.strip()) >= 15
            )
            if key in ("C02", "C03", "C05") and not row["files"]:
                assert status == (
                    "PENDING" if row["gold"]["ready"] else "NOT_APPLICABLE"
                )
            else:
                assert status != "NOT_APPLICABLE"
                if status != "PASS":
                    assert n["issues"] and any(
                        v[0] != "PASS"
                        for t, v in n["views"].items()
                        if t in row["views"]
                    )
        details.append(
            dict(
                id=row["id"],
                reviewer=reviewer,
                record_sha256=sha(encode(row)),
                semantic=checks,
            )
        )
    submit(stage, name, pin, reviewer, notes, model_label=model_label, runtime_context=runtime_context)
    write_lines(WORK / "decisions" / stage / (name + ".semantic.jsonl"), details)
