"""Join sealed proposals and offline proofs without modifying any creator snapshots."""

import sys
from copy import deepcopy
from expansion import (
    BASE,
    OUT,
    WORK,
    HERE,
    TF_HASHES,
    PIN,
    lines,
    read,
    encode,
    checked_delta,
    check_manifest,
    inputs,
    native_binding,
    sha,
    seal_shard,
    views,
    write_lines,
)
from d01_review import load
from d01_static import PINS, MIRROR, approve
from native_archive_probe import ROWS_SHA, CODE_SHA, PACKAGE_SHA, PACKAGE

FIRST = {
    "a": "d6704a0512f5d05b2088aec431a11536927fb7d22e52ec55bb672f08278f77f0",
    "b": "8b47d7147835f143d765b874b8dab87cca4e9953707f16e0f8f36a06db449a0d",
    "writer": "6fa408bb066812ce594218f3c254d4b1e481986970feb1cd108490e6153107e4",
    "cfn": "f22dea15165fa0b89fe3f600659d0139a723da20f8c5f6ed7b1da7545b545477",
}
E = BASE / "pending-writer-20261220-e01"
N = BASE / "native-archive-20261220-n01"
R = BASE / "source-rights-20261220-r01"
H = BASE / "source-history-20261220-r02"
SUP = WORK / "supplement"
PINS_ROOT = {
    R: "54b688f22775874f670634ec2882f61c92c90967c35f0895e94fa0872ced9312",
    H: "1b06b21c4892aafb33bc57c210803507b5bde316d0528f528f4fd2166f7cee23",
    E: "4cd9a2cbce7c0b4450796a6ca489b0487bc9594fa181b54e4d872102e4b0ec2e",
}
# Historical static.2 receipts were made at 7b1f563. Verify those immutable
# source pins instead of comparing them to the current execution helper.
STATIC_V2_SHA = "c64fd50c5c6ef07d6e4847e5a9ef1d6bac259a8218595bf4d2f49d420f6389c2"
LEGACY_RUNNER_SHA = "f13d7dbcf684530a2d64cd59f821a0d463f6d308c439d14ed563f23c9881d1db"


def h(path):
    return sha(path.read_bytes())


def digest(obj):
    return sha(encode(obj))


def project_hash(row):
    return {n: sha(c.encode()) for n, c in row["files"].items()}


def validate_log(p, archive=False):
    runs = p["commands"]
    assert p["status"] == "PASS"
    expected = [
        ["fmt", "-check"],
        [
            "init",
            "-input=false",
            "-backend=false",
            "-plugin-dir=" + str(MIRROR if archive else "/tmp/mirror"),
        ],
        ["validate", "-json"],
    ]
    if len(runs) == 4:
        expected.insert(0, ["fmt", "main.tf"])
    assert [c["command"][1:] for c in runs] == expected
    for c in runs:
        assert c["exit"] == 0 and c["command"][0] in (
            "terraform",
            "/tmp/av/bin/terraform",
        )
        if "stdout" in c:
            for stream in ("stdout", "stderr"):
                assert sha(c[stream].encode()) == c[stream + "_sha256"]
        else:
            assert sorted([c["stdout_sha256"], c["stderr_sha256"]]) == sorted(
                [sha(b""), sha(c["output"].encode())]
            )
    import json

    assert json.loads(runs[-1].get("stdout", runs[-1].get("output")))["valid"] is True


def verify_inputs():
    seeds, old = inputs()
    for root, pin in PINS_ROOT.items():
        check_manifest(root, "content-manifest.json", pin)
    assert h(WORK / "writer/rows.jsonl") == ROWS_SHA
    assert (
        h(N / "proof.json")
        == "6a96ecdfc959f3ed83bcc916be346b02a19b43f024c4ae7961d3e6554c9e1c41"
    )
    n = read(N / "proof.json")
    assert (
        n["source_rows_sha256"] == ROWS_SHA
        and n["tool_hashes"] == PINS
        and n["script_sha256"] == h(HERE / "native_archive_probe.py")
    )
    assert (
        n["project_sha256"] == {"main.tf": CODE_SHA}
        and h(N / "validation-project/main.tf") == CODE_SHA
    )
    assert (
        h(N / "official-SHA256SUMS.txt")
        == n["archive_provider"]["checksum_document_sha256"]
    )
    assert PACKAGE_SHA + "  " + PACKAGE in (N / "official-SHA256SUMS.txt").read_text()
    validate_log(n, True)
    assert (
        h(SUP / "proposals.json")
        == "ee1756657b69570b10b1146c87f3c168a275b48e543fc9ea3eae26c661adef1e"
    )
    assert (
        h(SUP / "improved.json")
        == "5ef001b5f5e2f69e92240744500baffff50af4de776e2ed66a5d4c2daae1d8e3"
    )
    return seeds, old


def e01(d, r):
    path = E / d["native_proof"]
    assert h(path) == d["native_proof_sha256"]
    p = read(path)
    ctx = p["context"]
    assert (
        digest(ctx) == p["context_sha256"]
        and ctx["tools"] == TF_HASHES
        and ctx["bank_manifest_sha256"] == PIN
    )
    assert ctx["project_sha256"] == project_hash(d) and ctx["plan_sha256"] == digest(
        d["plan"]
    )
    assert ctx["parents"][r["id"]] == dict(
        blueprint_sha256=digest(r["gold"]),
        student_sha256=digest(r["student"]),
        record_sha256=digest(r),
    )
    assert d["parent_record_sha256"] == digest(r)
    assert all(d[k] == r[k] for k in ["id", "source", "student", "gold"])
    assert h(E / "code" / r["source"] / "main.tf") == project_hash(d)["main.tf"]
    validate_log(p)
    return path


def bind(r, path, source):
    p = read(path)
    archive = "hashicorp/archive" in r["files"]["main.tf"]
    validate_log(p, archive)
    tools = PINS if archive else TF_HASHES
    if path.is_relative_to(SUP):
        assert p["source"] == r["source"] and p["tool_hashes"] == tools
        if p.get("profile") == "magi.native.d01.static.2":
            assert p["script_sha256"] == STATIC_V2_SHA and p["runner_sha256"] == LEGACY_RUNNER_SHA
        else:
            assert p.get("profile") == "magi.native.d01.static.3"
            assert p["script_sha256"] == h(HERE / "d01_static.py")
            assert p["runner_sha256"] == h(HERE / "native_safe.py")
            assert p["environment"]["real_home_preserved"] is True
            assert p["environment"]["ambient_aws_tf_settings_removed"] is True
        assert p["sha256"] == project_hash(r)["main.tf"] == h(path.with_suffix(".tf"))
        assert approve(r["files"]["main.tf"]) == archive
    elif path.is_relative_to(E):
        assert p["context"]["project_sha256"] == project_hash(r) and p["context"][
            "plan_sha256"
        ] == digest(r["plan"])
    else:
        assert (
            native_binding(r, p) == r["native_binding"] and h(path) == r["proof_sha256"]
        )
    key = dict(
        version="magi.native.d01.binding.2",
        project=project_hash(r),
        tools=tools,
        profile="aws-archive" if archive else "aws",
        record_id=r["id"],
        source=source,
        blueprint_sha256=digest(r["gold"]),
        input_sha256=digest(r["student"]),
        facts_sha256=digest({k: v for k, v in r["gold"].items() if k != "evidence"}),
        plan_sha256=digest(r["plan"]),
        proof_sha256=h(path),
        script_sha256=p.get("script_sha256")
        or p["context"].get("script_sha256")
        or p["context"]["native_script_sha256"],
        command_log_sha256=digest(p["commands"]),
        scope="STATIC_ONLY",
        attachments=r["student"]["files"],
    )
    if archive:
        key["archive_distribution_proof_sha256"] = h(N / "proof.json")
    r.update(
        native=dict(
            context=key,
            binding_sha256=digest(key),
            evidence=str(path.relative_to(BASE)),
            status="PASS",
        )
    )


def assemble(name, seeds):
    raw = load("first", name, FIRST[name])
    proposals = {d["id"]: d for d in lines(E / "records.jsonl")}
    p1 = read(SUP / "proposals.json")
    p2 = read(SUP / "improved.json")
    rows = []
    for prev in raw:
        r = deepcopy(prev)
        rows.append(r)
        if not r["gold"]["ready"]:
            continue
        s, i = r["source"], r["id"]
        if i in proposals:
            ep = e01(proposals[i], prev)
        if s in p2 or s in p1:
            version = "attempt2" if s in p2 else "attempt1"
            path = SUP / version / (s + ".json")
            r.update(
                files={"main.tf": path.with_suffix(".tf").read_text()},
                plan=(p2 if s in p2 else p1)[s]["plan"],
            )
            if i in proposals:
                assert r["files"] == proposals[i]["files"]
            if i in read(N / "proof.json")["ids"]:
                assert project_hash(r) == {"main.tf": CODE_SHA} and r.pop(
                    "quarantine_sha256"
                ) == digest(r["files"])
                r["limitations"] = [
                    "Caller must supply lambda.js. Runtime availability and handler not checked. No application package built."
                ]
                r["alignment"]["bindings"] = r["plan"]["bindings"]
                r["n01_evidence"] = h(N / "proof.json")
            source = "D01/" + version
        elif i in proposals:
            path = ep
            r.update(files=proposals[i]["files"], plan=proposals[i]["plan"])
            source = "E01"
        else:
            path = WORK / "writer" / r["proof"]
            source = "D01/writer"
            if "terraform_data" in r["files"]["main.tf"]:
                r["limitations"].append(
                    "The first CIDR selection persists. Reconcile external replacement or deletion before another run to avoid a second VPC."
                )
        r["revision"] += 1
        bind(r, path, source)
        r["alignment"]["patch"] = checked_delta(seeds[s]["files"], r["files"])
        r["alignment"]["target_bindings"] = r["plan"]["bindings"]
        r["views"] = views(r)
    return rows


def integrate(name):
    seeds, _ = verify_inputs()
    rows = assemble(name, seeds)
    seal_shard(name, rows, seeds, "integrated")


if __name__ == "__main__":
    assert __debug__
    for name in sys.argv[1:]:
        integrate(name)

INTEGRATED = dict(
    a="d5df4f8be6cb149712b264da4e0a8221e2dde8c8aa24edd54901c1476f693b66",
    b="b1d107dfadcd2a27915baff34f96b8d9c9b89d867632378554836c8d3e840885",
    cfn=FIRST["cfn"],
    writer="9a06386d81852452dab7896fd1f2a29189dc84923e058155bf907ed5d9f30087",
)


def decisions(stage, name, pin):
    rows = load(stage, name, pin)
    verdicts = lines(WORK / "decisions" / stage / (name + ".jsonl"))
    assert len(verdicts) == len(rows)
    for r, d in zip(rows, verdicts, strict=True):
        assert r["id"] == d["record_id"] and digest(r) == d["record_sha256"]
        assert d["manifest_sha256"] == pin and d["record_revision"] == r["revision"]
        assert d["reference_code_hashes"] == project_hash(r)
        assert d["input_sha256"] == digest(r["student"]) and d[
            "blueprint_sha256"
        ] == digest(r["gold"])
        assert d["human_review"] is False and d["reviewer"]
        from expansion import TASKS

        assert set(d["task_availability"]) == set(d["task_view_hashes"]) == set(TASKS)
        for task in TASKS:
            v = d["task_availability"][task]
            assert v["serialized"] == (task in r["views"])
            assert (
                v["sha256"]
                == d["task_view_hashes"][task]
                == (digest(r["views"][task]) if task in r["views"] else None)
            )
            if not v["serialized"]:
                assert v["status"] == (
                    "NOT_APPLICABLE" if r["gold"]["intent"] == "inspect" else "PENDING"
                )
    return {d["record_id"]: d for d in verdicts}


def finalize(name):
    seeds, _ = verify_inputs()
    rows = load("integrated", name, INTEGRATED[name])
    assert rows == assemble(name, seeds)
    for stage, pin in [("first", FIRST[name]), ("integrated", INTEGRATED[name])]:
        if stage == "integrated" and name not in ["a", "b"]:
            continue
        reports = decisions(stage, name, pin)
        assert all(d["verdict"] == "PASS" for d in reports.values())
    seal_shard(name, rows, seeds, "final")
