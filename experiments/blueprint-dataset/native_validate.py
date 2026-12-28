"""Kaggle CPU native checks. Never plan, apply, or contact AWS services."""

import hashlib
import json
import os
import shutil
import subprocess
import zipfile
from urllib.request import urlopen

TERRAFORM_VERSION = "1.17.2"
CFN_LINT_VERSION = "1.64.0"


def install_terraform(destination):
    destination.mkdir(parents=True, exist_ok=True)
    name = f"terraform_{TERRAFORM_VERSION}_linux_amd64.zip"
    base = f"https://releases.hashicorp.com/terraform/{TERRAFORM_VERSION}/"
    with urlopen(
        base + f"terraform_{TERRAFORM_VERSION}_SHA256SUMS", timeout=60
    ) as response:
        checksums = response.read().decode()
    expected = next(
        line.split()[0] for line in checksums.splitlines() if line.split()[-1] == name
    )
    archive = destination / name
    with urlopen(base + name, timeout=120) as response:
        archive.write_bytes(response.read())
    actual = hashlib.sha256(archive.read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError("Terraform download checksum mismatch")
    with zipfile.ZipFile(archive) as bundle:
        (destination / "terraform").write_bytes(bundle.read("terraform"))
    executable = destination / "terraform"
    executable.chmod(0o755)
    metadata = {
        "terraform_version": TERRAFORM_VERSION,
        "archive_url": base + name,
        "archive_sha256": actual,
        "checksum_source": base + f"terraform_{TERRAFORM_VERSION}_SHA256SUMS",
        "verification": "SHA256 over official HTTPS download; no independent signature verification",
        "cfn_lint_version": CFN_LINT_VERSION,
    }
    (destination / "tool-provenance.json").write_text(json.dumps(metadata, indent=2))
    archive.unlink()
    return executable


def native_check(project, source_format, directory, terraform, cache):
    directory.mkdir(parents=True, exist_ok=False)
    root = directory.resolve()
    for name, content in project["files"].items():
        target = (root / name).resolve()
        if not target.is_relative_to(root):
            raise ValueError("Target file escapes native check directory")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    environment = {
        **os.environ,
        "TF_IN_AUTOMATION": "1",
        "TF_INPUT": "0",
        "TF_PLUGIN_CACHE_DIR": str(cache),
        "AWS_EC2_METADATA_DISABLED": "true",
    }
    cache.mkdir(parents=True, exist_ok=True)
    logs = []

    def run(arguments, timeout=240):
        try:
            result = subprocess.run(
                arguments,
                cwd=root,
                env=environment,
                text=True,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
            log = {
                "arguments": [str(argument) for argument in arguments],
                "exit_code": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
        except (OSError, subprocess.TimeoutExpired) as error:
            log = {
                "arguments": [str(argument) for argument in arguments],
                "exit_code": None,
                "error": str(error),
            }
        logs.append(log)
        return log["exit_code"] == 0

    try:
        if source_format == "terraform":
            # Formatting changes whitespace only; record and validate the final HCL.
            passed = run([str(terraform), "fmt", "-recursive", "-no-color"])
            passed = passed and run(
                [str(terraform), "init", "-backend=false", "-input=false", "-no-color"]
            )
            passed = passed and run([str(terraform), "validate", "-json"])
            passed = passed and run(
                [str(terraform), "fmt", "-check", "-recursive", "-no-color"]
            )
            if passed:
                project["files"] = {
                    name: (root / name).read_text() for name in project["files"]
                }
        elif source_format == "cloudformation":
            templates = [
                name
                for name in project["files"]
                if name.endswith((".yaml", ".yml", ".json"))
            ]
            if len(templates) != 1:
                raise ValueError("Expected a single CloudFormation reference template")
            arguments = [
                "cfn-lint",
                "--format",
                "json",
                "--non-zero-exit-code",
                "error",
                "--template",
                templates[0],
            ]
            if project["deployment_context"].get("region"):
                arguments.extend(["--regions", project["deployment_context"]["region"]])
            passed = run(arguments)
        else:
            raise ValueError("Unknown native format")
        return {
            "parse": "PASS",
            "native_validate": "PASS" if passed else "FAIL",
            "deploy": "NOT_RUN",
            "aws_api_calls": False,
            "logs": logs,
        }
    finally:
        # Retain source/logs in the corpus ZIP, not hundreds of MB of provider caches.
        shutil.rmtree(root / ".terraform", ignore_errors=True)
        (root / ".terraform.lock.hcl").unlink(missing_ok=True)
