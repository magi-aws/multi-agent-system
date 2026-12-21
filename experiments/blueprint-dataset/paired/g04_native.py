"""Bind static.3 Terraform receipts to a complete bilingual project pair."""
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from d01_static import approve, validate, PINS, MIRROR
from d01_integrate import validate_log, digest, project_hash, h, N
from expansion import HERE, TF_HASHES, WORK, read, save, sha
from g02_batch import proof_context


def profile():
    return dict(version="magi.terraform.paired.g04.1", scope="static only",
                binder_sha256=h(Path(__file__)), script_sha256=h(HERE / "d01_static.py"),
                runner_sha256=h(HERE / "native_safe.py"), tools=PINS,
                archive_distribution_evidence_sha256=h(N / "proof.json"))


def context(pair, pins):
    assert len(pair) == 2 and len({r["id"] for r in pair}) == 2
    assert len({r["source"] for r in pair}) == 1
    for r in pair:
        assert r["gold"]["ready"] and r["gold"]["output_format"] == "terraform"
        assert set(r["files"]) == {"main.tf"} and r["plan"]
        assert r["plan"]["bindings"] == r["alignment"]["bindings"]
    return dict(**proof_context(pair, pins), parent_records={
        r["id"]: r["parent_record_sha256"] for r in pair})


def verify(proof, pair, pins):
    assert pins == profile() and proof["context"] == context(pair, pins)
    assert proof["context_sha256"] == digest(proof["context"])
    r = pair[0]
    archive = approve(r["files"]["main.tf"])
    assert proof["profile"] == "magi.native.d01.static.3" and proof["source"] == r["source"]
    assert proof["file"] == "main.tf" and proof["sha256"] == project_hash(r)["main.tf"]
    assert proof["tool_hashes"] == (PINS if archive else TF_HASHES)
    for key in ("script_sha256", "runner_sha256"):
        assert proof[key] == pins[key]
    mirror = str(MIRROR if archive else "/tmp/mirror")
    config = ('provider_installation {\n filesystem_mirror {\n path = ' + json.dumps(mirror) +
              '\n include = ["registry.terraform.io/hashicorp/aws", "registry.terraform.io/hashicorp/archive"]\n }\n}\n')
    assert proof["environment"] == dict(real_home_preserved=True, ambient_aws_tf_settings_removed=True,
                                        aws_credentials_config_sha256=sha(b""),
                                        terraform_cli_config_sha256=sha(config.encode()))
    validate_log(proof, archive)
    assert len(proof["commands"]) == 3
    for command in proof["commands"]:
        assert command["output"] == command["stdout"] + command["stderr"]


def bind(rows, stage, name):
    root = WORK / stage / (name + "-proofs")
    pins = profile()
    save(root / "profile.json", pins)
    for source in sorted({r["source"] for r in rows}):
        assert re.fullmatch("tf-[a-f0-9]{16}", source)
        pair = [r for r in rows if r["source"] == source]
        context(pair, pins)
        path = root / (source + ".json")
        with TemporaryDirectory(dir=root) as tmp:
            validate(source, pair[0]["files"]["main.tf"], Path(tmp))
            proof = read(Path(tmp) / path.name)
            code = (Path(tmp) / (source + ".tf")).read_bytes().decode()
        if proof["status"] != "PASS":
            save(root / (source + ".failed.json"), proof)
            raise ValueError("Static validation failed for " + source)
        for r in pair:
            r["files"] = {"main.tf": code}
        ctx = context(pair, pins)
        proof.update(context=ctx, context_sha256=digest(ctx))
        verify(proof, pair, pins)
        save(path, proof)
        for r in pair:
            r.update(native_status="PASS", native_proof="native/" + path.name,
                     native_proof_sha256=h(path))
