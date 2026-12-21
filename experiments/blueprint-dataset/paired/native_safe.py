"""Native checks with explicit AWS/config isolation and the real home preserved.

The old native.py remains immutable verifier input for historical receipts.
New executions use this runner; no plan/apply or arbitrary source execution.
"""

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path


BIN = Path("/tmp/av/bin")
MIRROR = Path("/tmp/mirror")


def filehash(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def environment(directory):
    empty = directory / ".native-empty-aws-config"
    empty.write_bytes(b"")
    empty.chmod(0o600)
    config = directory / ".native-terraform.tfrc"
    config.write_text("provider_installation {\n filesystem_mirror {\n path = " +
        json.dumps(str(MIRROR)) + '\n include = ["registry.terraform.io/hashicorp/aws", "registry.terraform.io/hashicorp/archive"]\n }\n}\n')
    result = {key: value for key, value in os.environ.items()
        if not key.startswith(("AWS_", "TF_", "HCP_", "TFC_"))}
    result.update(PATH=str(BIN) + ":/usr/bin:/bin", CHECKPOINT_DISABLE="1",
        AWS_EC2_METADATA_DISABLED="true", AWS_SHARED_CREDENTIALS_FILE=str(empty),
        AWS_CONFIG_FILE=str(empty), TF_CLI_CONFIG_FILE=str(config))
    assert result.get("HOME") == os.environ.get("HOME")
    return result


def run(directory, arguments):
    env = environment(directory)
    result = subprocess.run(arguments, cwd=directory, env=env, capture_output=True,
                            timeout=150, check=False)
    return {"command": arguments, "exit": result.returncode,
        "stdout": result.stdout.decode(errors="replace"),
        "stderr": result.stderr.decode(errors="replace"),
        "stdout_sha256": sha(result.stdout), "stderr_sha256": sha(result.stderr),
        "output": (result.stdout + result.stderr).decode(errors="replace")}


def fmt(code):
    with tempfile.TemporaryDirectory(prefix="magi-native-fmt-") as temporary:
        directory = Path(temporary)
        target = directory / "main.tf"
        target.write_bytes(code.encode())
        result = run(directory, ["terraform", "fmt", "main.tf"])
        if result["exit"]:
            raise ValueError("Terraform formatting failed: " + result["output"])
        return target.read_text()


def check(name, code):
    if name != "main.tf":
        raise ValueError("This profile supports a single Terraform project only")
    with tempfile.TemporaryDirectory(prefix="magi-native-check-") as temporary:
        directory = Path(temporary)
        target = directory / name
        target.write_bytes(code.encode())
        commands = [["terraform", "fmt", "-check"], ["terraform", "init", "-input=false",
            "-backend=false", "-plugin-dir=" + str(MIRROR)], ["terraform", "validate", "-json"]]
        logs = []
        for arguments in commands:
            logs.append(run(directory, arguments))
            if logs[-1]["exit"]:
                break
        valid = len(logs) == 3 and not any(row["exit"] for row in logs)
        valid = valid and json.loads(logs[-1]["stdout"])["valid"] is True
        return {"file": name, "sha256": filehash(target), "commands": logs,
            "status": "PASS" if valid else "FAIL", "environment": {
                "real_home_preserved": True, "ambient_aws_tf_settings_removed": True,
                "aws_credentials_config_sha256": filehash(directory / ".native-empty-aws-config"),
                "terraform_cli_config_sha256": filehash(directory / ".native-terraform.tfrc")}}
