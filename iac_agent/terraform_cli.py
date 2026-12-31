"""Run Terraform's static checks against a local provider mirror."""

from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import threading
from time import monotonic
from selectors import DefaultSelector, EVENT_READ
import subprocess
from tempfile import TemporaryDirectory

from . import activity
from .terraform import FILE_NAME
from .budget import limited, timeout as budget_timeout


INIT_CHECK = "terraform.init"
VALIDATE_CHECK = "terraform.validate"
INIT_ARGS = ("init", "-backend=false", "-input=false", "-lockfile=readonly", "-no-color")
VALIDATE_ARGS = ("validate", "-json")


_slots = threading.BoundedSemaphore(4)
_validator = threading.Lock()
# The same file, provider and Terraform always validate the same way. A failure may be a passing problem, so only passes are kept.
_passed = OrderedDict()


def _remember(key, checks):
    if all(check["status"] == "PASS" for check in checks):
        _passed[key] = deepcopy(checks)
        while len(_passed) > 256:
            _passed.popitem(last=False)
    return checks


def run_bounded(command, root, env):
    deadline = monotonic() + budget_timeout(45)
    bootstrap = Path(__file__).with_name("terraform_child.py")
    with subprocess.Popen([sys.executable, "-I", str(bootstrap), *command], cwd=root,
                          env={**env, "GOMAXPROCS": "2", "GOMEMLIMIT": "512MiB"},
                          start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        try:
            output = bytearray()
            with DefaultSelector() as selector:
                selector.register(child.stdout, EVENT_READ)
                while True:
                    if monotonic() >= deadline or not selector.select(deadline - monotonic()):
                        raise subprocess.TimeoutExpired(command, 45)
                    chunk = os.read(child.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    output.extend(chunk)
                    if len(output) > 1024 * 1024:
                        raise ValueError("Terraform output exceeded limit")
            return subprocess.CompletedProcess(command, child.wait(timeout=deadline - monotonic()), output)
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


class TerraformCLI:
    def __init__(self, executable: str, mirror: Path, lockfile: Path):
        self.executable = executable
        self.mirror = mirror.resolve(strict=True)
        self.lock = lockfile.read_text(encoding="utf-8")
        if not self.mirror.is_dir() or not self.lock:
            raise ValueError("Dùng provider mirror hợp lệ và lockfile khác rỗng.")

    @classmethod
    def configured(cls):
        path = shutil.which(os.getenv("IAC_TERRAFORM_BIN", "terraform"))
        mirror = os.getenv("IAC_PROVIDER_MIRROR")
        lockfile = os.getenv("IAC_PROVIDER_LOCKFILE")
        if not path or not mirror or not lockfile:
            return None
        return cls(str(Path(path).resolve()), Path(mirror), Path(lockfile))

    def check(self, candidate: str) -> list[dict]:
        with TemporaryDirectory(prefix="iac-terraform-") as temp:
            root = Path(temp)
            (root / FILE_NAME).write_text(candidate, encoding="utf-8")
            (root / ".terraform.lock.hcl").write_text(self.lock, encoding="utf-8")
            config = root / "terraform.rc"
            config.write_text(
                "disable_checkpoint = true\nprovider_installation {\n  filesystem_mirror {\n"
                f"    path = {json.dumps(str(self.mirror))}\n"
                '    include = ["registry.terraform.io/hashicorp/aws"]\n  }\n}\n',
                encoding="utf-8",
            )
            env = {
                "PATH": os.defpath,
                "HOME": temp,
                "TF_CLI_CONFIG_FILE": str(config),
                "TF_IN_AUTOMATION": "1",
                "AWS_EC2_METADATA_DISABLED": "true",
            }
            init = self._run_check(INIT_CHECK, INIT_ARGS, root, env)
            if init["status"] != "PASS":
                return [init, {"id": VALIDATE_CHECK, "required": True, "status": "SKIPPED"}]
            return [init, self._run_check(VALIDATE_CHECK, VALIDATE_ARGS, root, env)]

    @limited('tool')
    def _run_check(self, name, args, root, env):
        with activity.step("Reviewer", "tool", name.replace(".", " ")) as seen:
            check = self._run_command(name, args, root, env)
            seen["status"] = "done" if check["status"] == "PASS" else "failed"
            return check

    def _run_command(self, name, args, root, env):
        try:
            completed = run_bounded([self.executable, *args], root, env)
            passed = completed.returncode == 0
            evidence = {"exit_code": completed.returncode}
            if name == VALIDATE_CHECK:
                decoded = json.loads(completed.stdout)
                if not isinstance(decoded, dict) or type(decoded.get("valid")) is not bool:
                    raise ValueError("Invalid Terraform diagnostics")
                passed = passed and decoded["valid"]
                evidence["diagnostics"] = [
                    {key: diagnostic[key][:300] for key in ("severity", "address")
                     if isinstance(diagnostic.get(key), str)}
                    for diagnostic in decoded.get("diagnostics", [])[:8]
                ]
            return {"id": name, "required": True, "status": "PASS" if passed else "FAIL", "evidence": evidence}
        except (OSError, TypeError, ValueError, subprocess.TimeoutExpired):
            return {
                "id": name, "required": True, "status": "UNKNOWN",
                "evidence": {"reason": "Tool unavailable, timed out or returned invalid output"},
            }


def terraform_checks(candidate: str, cli: TerraformCLI | None, required: bool, progress=None) -> list[dict]:
    if required and cli:
        key = sha256("\0".join((cli.executable, str(cli.mirror), cli.lock, candidate)).encode()).hexdigest()
        if key in _passed:
            activity.note("Reviewer", "tool", "terraform validate", cached=True)
            return deepcopy(_passed[key])
        if not _slots.acquire(blocking=False):
            return [{"id": name, "required": True, "status": "UNKNOWN",
                     "evidence": {"reason": "Terraform validation queue full"}} for name in (INIT_CHECK, VALIDATE_CHECK)]
        try:
            waiting = not _validator.acquire(blocking=False)
            if waiting:
                if progress:
                    progress("WAITING_TERRAFORM")
                if not _validator.acquire(timeout=budget_timeout(90)):
                    return [{"id": name, "required": True, "status": "UNKNOWN",
                             "evidence": {"reason": "Terraform queue timeout"}} for name in (INIT_CHECK, VALIDATE_CHECK)]
            try:
                if waiting and progress:
                    progress("VALIDATING")
                # Someone else may have checked the same file while this run waited.
                return deepcopy(_passed[key]) if key in _passed else _remember(key, cli.check(candidate))
            finally:
                _validator.release()
        finally:
            _slots.release()
    if required:
        status, reason = "UNKNOWN", "Terraform binary, explicit provider mirror and lockfile required"
    else:
        status, reason = "SKIPPED", "Outside the catalog verification profile"
    return [{"id": name, "required": required, "status": status, "evidence": {"reason": reason}}
            for name in (INIT_CHECK, VALIDATE_CHECK)]
