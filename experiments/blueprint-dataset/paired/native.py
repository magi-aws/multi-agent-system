"""VM-only, offline after provisioning. No ambient AWS credentials."""

import hashlib, subprocess, tempfile, json
from pathlib import Path

BIN = Path("/tmp/av/bin")
MIRROR = Path("/tmp/mirror")


def sha(data):
    return hashlib.sha256(
        data if isinstance(data, bytes) else data.encode()
    ).hexdigest()


def filehash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def tools():
    hashes = {
        p.name: filehash(p)
        for p in [
            BIN / "terraform",
            BIN / "cfn-lint",
            *MIRROR.rglob("terraform-provider-*"),
        ]
    }
    assert (
        hashes["terraform"]
        == "dbfef0be43ba2117481be510d3b83a2d8cdfa6ae7ec69c5aeb04b3947956ff7e"
    )
    assert (
        hashes["terraform-provider-aws_v6.36.0_x5"]
        == "6d6a1e9d5392bca741afea107fb4dfc7043a8f433ad7bb9f6822dde1cbeec031"
    )
    return dict(
        hashes=hashes,
        packages=subprocess.check_output(
            [BIN / "pip", "freeze"], text=True
        ).splitlines(),
    )


def run(d, args):
    p = subprocess.run(
        args,
        cwd=d,
        env=dict(
            PATH=str(BIN) + ":/usr/bin:/bin",
            HOME=str(d),
            CHECKPOINT_DISABLE="1",
            AWS_EC2_METADATA_DISABLED="true",
        ),
        capture_output=True,
        timeout=120,
    )
    return dict(
        command=args,
        exit=p.returncode,
        stdout_sha256=sha(p.stdout),
        stderr_sha256=sha(p.stderr),
        output=(p.stdout + p.stderr).decode(errors="replace"),
    )


def check(name, code):
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        f = d / name
        f.write_text(code)
        commands = [["cfn-lint", name]]
        if name == "main.tf":
            commands = [
                ["terraform", "fmt", "-check"],
                [
                    "terraform",
                    "init",
                    "-input=false",
                    "-backend=false",
                    "-plugin-dir=" + str(MIRROR),
                ],
                ["terraform", "validate", "-json"],
            ]
        logs = []
        for args in commands:
            logs.append(run(d, args))
            if logs[-1]["exit"]:
                break
        return dict(
            file=name,
            sha256=filehash(f),
            commands=logs,
            status="FAIL" if logs[-1]["exit"] else "PASS",
        )


def fmt(code):
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "main.tf"
        f.write_text(code)
        result = run(f.parent, ["terraform", "fmt", "main.tf"])
        if result["exit"]:
            raise ValueError(result)
        return f.read_text()
