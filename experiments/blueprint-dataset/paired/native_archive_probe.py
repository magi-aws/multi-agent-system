"""Probe a pinned archive-provider profile; never invent missing Lambda source.

The input is the exact D01 proposal. Static validation runs with no lambda.js,
AWS credentials, backend initialization, plan, apply, or application execution.
This produces native evidence, not a semantic approval or a deployable claim.
"""

import argparse
import hashlib
import json
import os
import platform
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile

TF_SHA = "dbfef0be43ba2117481be510d3b83a2d8cdfa6ae7ec69c5aeb04b3947956ff7e"
AWS_SHA = "6d6a1e9d5392bca741afea107fb4dfc7043a8f433ad7bb9f6822dde1cbeec031"
PACKAGE_SHA = "7140a46d748fdd12212161445c46bbbf30a3f4586c6ac97dd497f0c2565fe949"
ROWS_SHA = "6dfc12e20bf38974e2f11123cba9584de8869797ed194918c663f5de43e6a892"
CODE_SHA = "b19a5f353ecff8f67899b8c4285affce45afc00c100122aac2263c0d206e5d01"
BASE_URL = "https://releases.hashicorp.com/terraform-provider-archive/2.7.1/"
PACKAGE = "terraform-provider-archive_2.7.1_linux_amd64.zip"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def fetch(name, limit=40_000_000):
    with urlopen(
        Request(BASE_URL + name, headers={"User-Agent": "MAGI-native-profile-probe"}),
        timeout=60,
    ) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Provider evidence exceeds byte limit")
    return data


def run(args):
    if platform.machine() != "x86_64":
        raise ValueError("This pinned profile is Linux amd64 only")
    args.output = args.output.resolve()
    args.cache = args.cache.resolve()
    if (
        not args.output.is_relative_to(Path("/home/ubuntu/magi-dataset-artifacts"))
        or not args.cache.is_relative_to(Path("/tmp"))
        or args.cache.is_relative_to(args.output)
        or args.output.is_relative_to(args.cache)
    ):
        raise ValueError("Use separate VM artifact and temporary provider-cache roots")
    raw = args.writer_rows.read_bytes()
    if sha(raw) != ROWS_SHA:
        raise ValueError("D01 writer rows changed")
    rows = [json.loads(line) for line in raw.splitlines()]
    selected = [
        r
        for r in rows
        if r["id"] in ["tf-ac0310047d82f8b8-en", "tf-ac0310047d82f8b8-vi"]
    ]
    if len(selected) != 2 or selected[0]["files"] != selected[1]["files"]:
        raise ValueError("Expected the two byte-identical D01 Lambda proposals")
    code = selected[0]["files"]["main.tf"].encode()
    if sha(code) != CODE_SHA:
        raise ValueError("Lambda proposal code changed")
    terraform = Path("/tmp/av/bin/terraform")
    providers = list(Path("/tmp/mirror").rglob("terraform-provider-aws_v6.36.0_x5"))
    if (
        file_sha(terraform) != TF_SHA
        or len(providers) != 1
        or file_sha(providers[0]) != AWS_SHA
    ):
        raise ValueError("Existing native tool pin mismatch")
    args.output.mkdir(parents=True, exist_ok=False)
    args.cache.mkdir(parents=True, exist_ok=False)
    checksums = fetch("terraform-provider-archive_2.7.1_SHA256SUMS", 30_000)
    if PACKAGE_SHA + "  " + PACKAGE not in checksums.decode():
        raise ValueError("Official checksum document differs from the source pin")
    package = fetch(PACKAGE)
    if sha(package) != PACKAGE_SHA:
        raise ValueError("Archive provider package checksum mismatch")
    package_path = args.cache / PACKAGE
    package_path.write_bytes(package)
    mirror = args.cache / "mirror"
    archive_dir = mirror / "registry.terraform.io/hashicorp/archive/2.7.1/linux_amd64"
    archive_dir.mkdir(parents=True)
    with ZipFile(package_path) as z:
        executables = [
            name
            for name in z.namelist()
            if Path(name).name == name
            and name.startswith("terraform-provider-archive_v2.7.1_")
        ]
        if len(executables) != 1:
            raise ValueError("Unexpected official provider archive layout")
        binary = archive_dir / executables[0]
        binary.write_bytes(z.read(executables[0]))
        binary.chmod(0o755)
    aws_link = (
        mirror
        / "registry.terraform.io/hashicorp/aws/6.36.0/linux_amd64"
        / providers[0].name
    )
    aws_link.parent.mkdir(parents=True)
    aws_link.symlink_to(providers[0].resolve())
    tool_hashes = {
        "terraform": TF_SHA,
        providers[0].name: AWS_SHA,
        binary.name: file_sha(binary),
    }
    project = args.output / "validation-project"
    project.mkdir()
    (project / "main.tf").write_bytes(code)
    cli_config = args.cache / "terraform.tfrc"
    cli_config.write_text(
        "provider_installation {\n filesystem_mirror {\n path = "
        + json.dumps(str(mirror))
        + '\n include = ["registry.terraform.io/hashicorp/aws", "registry.terraform.io/hashicorp/archive"]\n }\n}\n'
    )
    credentials = args.cache / "empty-aws-config"
    credentials.write_text("")
    credentials.chmod(0o600)
    # Preserve the real HOME. Ignore ambient AWS/TF settings through explicit
    # empty credential/config files and a provider-installation allowlist.
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("AWS_", "TF_", "HCP_", "TFC_"))
    }
    env.update(
        {
            "PATH": str(terraform.parent) + ":/usr/bin:/bin",
            "CHECKPOINT_DISABLE": "1",
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_SHARED_CREDENTIALS_FILE": str(credentials),
            "AWS_CONFIG_FILE": str(credentials),
            "TF_CLI_CONFIG_FILE": str(cli_config),
        }
    )
    commands = [
        [str(terraform), "fmt", "-check"],
        [
            str(terraform),
            "init",
            "-input=false",
            "-backend=false",
            "-plugin-dir=" + str(mirror),
        ],
        [str(terraform), "validate", "-json"],
    ]
    logs = []
    started = datetime.now(UTC).isoformat()
    for command in commands:
        result = subprocess.run(
            command, cwd=project, env=env, capture_output=True, timeout=150, check=False
        )
        logs.append(
            {
                "command": command,
                "exit": result.returncode,
                "stdout": result.stdout.decode(errors="replace"),
                "stderr": result.stderr.decode(errors="replace"),
                "stdout_sha256": sha(result.stdout),
                "stderr_sha256": sha(result.stderr),
            }
        )
        if result.returncode:
            break
    status = (
        "PASS"
        if len(logs) == 3
        and not any(row["exit"] for row in logs)
        and json.loads(logs[-1]["stdout"])["valid"]
        else "FAIL"
    )
    if (
        file_sha(terraform) != TF_SHA
        or file_sha(providers[0]) != AWS_SHA
        or file_sha(binary) != tool_hashes[binary.name]
    ):
        raise ValueError("A native executable changed during validation")
    if (
        (project / "lambda.js").exists()
        or (project / "lambda_function_payload.zip").exists()
        or file_sha(project / "main.tf") != CODE_SHA
    ):
        raise ValueError("Static validation changed a source or application artifact")
    proof = {
        "status": status,
        "ids": [r["id"] for r in selected],
        "started": started,
        "finished": datetime.now(UTC).isoformat(),
        "project_sha256": {"main.tf": CODE_SHA},
        "source_rows_sha256": ROWS_SHA,
        "script_sha256": file_sha(Path(__file__)),
        "tool_hashes": tool_hashes,
        "archive_provider": {
            "version": "2.7.1",
            "platform": "linux_amd64",
            "package_url": BASE_URL + PACKAGE,
            "package_sha256": PACKAGE_SHA,
            "checksum_document_url": BASE_URL
            + "terraform-provider-archive_2.7.1_SHA256SUMS",
            "checksum_document_sha256": sha(checksums),
        },
        "commands": logs,
        "caller_owned_assets": {
            "lambda.js": {
                "supplied": False,
                "required_for": "packaging, plan/apply and deployment",
            }
        },
        "scope": "Static configuration validation only; no application source was supplied or executed. Runtime/handler availability and deployment are unverified.",
        "semantic_review": "PENDING",
        "training_ready": False,
    }
    (args.output / "proof.json").write_text(json.dumps(proof, indent=2) + "\n")
    (args.output / "official-SHA256SUMS.txt").write_bytes(checksums)
    print(
        json.dumps(
            {
                "status": status,
                "rows": len(selected),
                "proof": str(args.output / "proof.json"),
                "external_asset_supplied": False,
                "semantic_review": "PENDING",
                "training_ready": False,
            }
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--writer-rows", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
