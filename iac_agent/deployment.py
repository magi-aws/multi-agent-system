"""Opt-in, saved-plan Terraform deployment with an explicit apply approval gate."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import uuid

from .contracts import RequestError
from .hcl import load_hcl
from .terraform import FILE_NAME, sha256


ACTIVE = {"PLANNING", "AWAITING_APPROVAL", "APPLYING"}
ACCOUNT_ID = re.compile(r"^[0-9]{12}$")
BUCKET_NAME = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
VARIABLE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_snapshot(row) -> dict:
    value = json.loads(row[0])
    return value


class DeploymentStore:
    """Keep deployment status and approval hashes beside the engine's run database."""

    def __init__(self, path: Path):
        self.path = Path(path)
        with closing(sqlite3.connect(self.path, timeout=15)) as conn, conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS deployments (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    payload TEXT NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS deployments_run_id ON deployments(run_id)")
        self.recover_interrupted()

    def recover_interrupted(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for identifier, raw in conn.execute("SELECT id, payload FROM deployments"):
                value = json.loads(raw)
                if value["status"] == "PLANNING":
                    value.update(status="FAILED", error={
                        "code": "PLAN_INTERRUPTED",
                        "message": "The server restarted during planning. Create a fresh plan.",
                    })
                    value["run_version"] += 1
                    value["updated_at"] = _now()
                    conn.execute("UPDATE deployments SET payload=? WHERE id=?",
                                 (json.dumps(value, sort_keys=True), identifier))
                elif value["status"] == "APPLYING":
                    value.update(status="RECONCILIATION_REQUIRED", error={
                        "code": "APPLY_OUTCOME_UNKNOWN",
                        "message": "The server restarted during apply. Inspect AWS and remote state before planning again.",
                    })
                    value["run_version"] += 1
                    value["updated_at"] = _now()
                    conn.execute("UPDATE deployments SET payload=? WHERE id=?",
                                 (json.dumps(value, sort_keys=True), identifier))

    def create(self, run_id: str, account_id: str) -> tuple[dict, bool]:
        identifier = uuid.uuid4().hex
        value = {
            "deployment_id": identifier,
            "run_id": run_id,
            "run_version": 1,
            "status": "PLANNING",
            "expected_account_id": account_id,
            "created_at": _now(),
            "updated_at": _now(),
        }
        with closing(sqlite3.connect(self.path, timeout=15)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            active = conn.execute("SELECT payload FROM deployments WHERE run_id=?", (run_id,)).fetchall()
            for (raw,) in active:
                old = json.loads(raw)
                if old["status"] in ACTIVE:
                    if old.get("expected_account_id") != account_id:
                        raise RequestError(409, "DEPLOYMENT_IN_PROGRESS",
                                           "A deployment for this run is already in progress.")
                    return old, False
            conn.execute("INSERT INTO deployments VALUES (?,?,?)",
                         (identifier, run_id, json.dumps(value, sort_keys=True)))
        return value, True

    def get(self, identifier: str) -> dict:
        with closing(sqlite3.connect(self.path, timeout=15)) as conn:
            row = conn.execute("SELECT payload FROM deployments WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise RequestError(404, "DEPLOYMENT_NOT_FOUND", "Deployment not found.")
        return _read_snapshot(row)

    def update(self, identifier: str, expected_status: str, status: str, **changes) -> dict | None:
        with closing(sqlite3.connect(self.path, timeout=15)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT payload FROM deployments WHERE id=?", (identifier,)).fetchone()
            if not row:
                return None
            value = _read_snapshot(row)
            if value["status"] != expected_status:
                return None
            value.update(changes, status=status, updated_at=_now(), run_version=value["run_version"] + 1)
            conn.execute("UPDATE deployments SET payload=? WHERE id=?",
                         (json.dumps(value, sort_keys=True), identifier))
            return value

    def approve(self, identifier: str, expected_version: int, plan_sha256: str) -> dict:
        expired = False
        with closing(sqlite3.connect(self.path, timeout=15)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT payload FROM deployments WHERE id=?", (identifier,)).fetchone()
            if not row:
                raise RequestError(404, "DEPLOYMENT_NOT_FOUND", "Deployment not found.")
            value = _read_snapshot(row)
            if value["status"] != "AWAITING_APPROVAL":
                raise RequestError(409, "DEPLOYMENT_NOT_APPROVABLE", "Deployment is not waiting for approval.")
            if value["run_version"] != expected_version:
                raise RequestError(409, "STALE_DEPLOYMENT", "Reload the deployment before approving it.")
            if value.get("plan_sha256") != plan_sha256:
                raise RequestError(409, "PLAN_CHANGED", "The saved plan hash does not match this approval.")
            expiry = datetime.fromisoformat(value["plan_expires_at"])
            if expiry <= datetime.now(timezone.utc):
                value.update(status="EXPIRED", error={
                    "code": "PLAN_EXPIRED", "message": "The saved plan expired. Create a new plan."
                })
                value["run_version"] += 1
                value["updated_at"] = _now()
                conn.execute("UPDATE deployments SET payload=? WHERE id=?",
                             (json.dumps(value, sort_keys=True), identifier))
                expired = True
            else:
                value.update(status="APPLYING", updated_at=_now(), run_version=value["run_version"] + 1)
                conn.execute("UPDATE deployments SET payload=? WHERE id=?",
                             (json.dumps(value, sort_keys=True), identifier))
        if expired:
            raise RequestError(409, "PLAN_EXPIRED", "The saved plan expired. Create a new plan.")
        return value

    def expire_due(self) -> list[str]:
        expired = []
        now = datetime.now(timezone.utc)
        with closing(sqlite3.connect(self.path, timeout=15)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for identifier, raw in conn.execute("SELECT id, payload FROM deployments"):
                value = _read_snapshot((raw,))
                if value["status"] != "AWAITING_APPROVAL":
                    continue
                if datetime.fromisoformat(value["plan_expires_at"]) > now:
                    continue
                value.update(status="EXPIRED", error={
                    "code": "PLAN_EXPIRED", "message": "The saved plan expired. Create a fresh plan."
                }, run_version=value["run_version"] + 1, updated_at=_now())
                conn.execute("UPDATE deployments SET payload=? WHERE id=?",
                             (json.dumps(value, sort_keys=True), identifier))
                expired.append(identifier)
        return expired


class DeploymentService:
    """Run `terraform plan`, then apply only that saved, explicitly approved plan."""

    def __init__(self, run_store, *, root: Path, terraform: str, mirror: Path, lockfile: Path,
                 backend_bucket: str, backend_region: str, backend_prefix: str,
                 allowed_accounts: set[str], plan_ttl_hours: int = 24,
                 plan_timeout: int = 600, apply_timeout: int = 1800):
        self.run_store = run_store
        self.store = DeploymentStore(run_store.path)
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root.chmod(stat.S_IRWXU)
        self.terraform = terraform
        self.mirror = Path(mirror).resolve(strict=True)
        self.lockfile = Path(lockfile).resolve(strict=True)
        self.backend_bucket = backend_bucket
        self.backend_region = backend_region
        self.backend_prefix = backend_prefix.strip("/")
        self.allowed_accounts = allowed_accounts
        self.plan_ttl = timedelta(hours=plan_ttl_hours)
        self.plan_timeout = plan_timeout
        self.apply_timeout = apply_timeout
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="iac-deployment")
        self._cleanup_expired()

    @classmethod
    def configured(cls, run_store, *, api_token: str | None):
        enabled = os.getenv("IAC_DEPLOYMENT_ENABLED", "0").strip() == "1"
        if not enabled:
            return None
        if not api_token:
            raise ValueError("IAC_API_TOKEN is required when AWS deployment is enabled.")
        from .terraform_cli import TerraformCLI

        validator = TerraformCLI.configured()
        if validator is None:
            raise ValueError("AWS deployment requires IAC_TERRAFORM_BIN, IAC_PROVIDER_MIRROR and IAC_PROVIDER_LOCKFILE.")
        cls._require_s3_lockfile_support(validator.executable)
        bucket = os.getenv("IAC_DEPLOYMENT_BACKEND_BUCKET", "").strip()
        region = os.getenv("IAC_DEPLOYMENT_BACKEND_REGION", "").strip()
        prefix = os.getenv("IAC_DEPLOYMENT_BACKEND_PREFIX", "magi/deployments").strip("/")
        raw_accounts = os.getenv("IAC_DEPLOYMENT_ALLOWED_ACCOUNT_IDS", "")
        accounts = {item.strip() for item in raw_accounts.split(",") if item.strip()}
        if not BUCKET_NAME.fullmatch(bucket):
            raise ValueError("IAC_DEPLOYMENT_BACKEND_BUCKET must be a valid S3 bucket name.")
        if not re.fullmatch(r"[a-z]{2}(?:-gov)?-[a-z]+-\d", region):
            raise ValueError("IAC_DEPLOYMENT_BACKEND_REGION must be an AWS region.")
        if not prefix or any(part in {".", ".."} for part in prefix.split("/")) or not re.fullmatch(r"[A-Za-z0-9/_-]+", prefix):
            raise ValueError("IAC_DEPLOYMENT_BACKEND_PREFIX may contain only letters, numbers, slash, underscore and hyphen.")
        if not accounts or any(not ACCOUNT_ID.fullmatch(item) for item in accounts):
            raise ValueError("Set IAC_DEPLOYMENT_ALLOWED_ACCOUNT_IDS to one or more 12-digit AWS account IDs.")
        try:
            ttl = int(os.getenv("IAC_DEPLOYMENT_PLAN_TTL_HOURS", "24"))
            plan_timeout = int(os.getenv("IAC_DEPLOYMENT_PLAN_TIMEOUT", "600"))
            apply_timeout = int(os.getenv("IAC_DEPLOYMENT_APPLY_TIMEOUT", "1800"))
        except ValueError:
            raise ValueError("Deployment timeouts must be integers.") from None
        if not 1 <= ttl <= 72 or not 30 <= plan_timeout <= 1800 or not 60 <= apply_timeout <= 3600:
            raise ValueError("Deployment TTL/timeouts are outside their supported range.")
        root = Path(os.getenv("IAC_DEPLOYMENT_ROOT", ".iac-agent/deployments"))
        if not root.is_absolute():
            root = Path.cwd() / root
        return cls(run_store, root=root, terraform=validator.executable, mirror=validator.mirror,
                   lockfile=Path(os.getenv("IAC_PROVIDER_LOCKFILE", "")), backend_bucket=bucket,
                   backend_region=region, backend_prefix=prefix, allowed_accounts=accounts,
                   plan_ttl_hours=ttl, plan_timeout=plan_timeout, apply_timeout=apply_timeout)

    def close(self):
        self.executor.shutdown(wait=True)

    @staticmethod
    def _require_s3_lockfile_support(terraform: str):
        try:
            completed = subprocess.run([terraform, "version", "-json"], capture_output=True,
                                       timeout=10, check=False)
            value = json.loads(completed.stdout) if completed.returncode == 0 else {}
            match = re.match(r"^(\d+)\.(\d+)\.(\d+)", value.get("terraform_version", ""))
            version = tuple(map(int, match.groups())) if match else ()
        except (OSError, subprocess.TimeoutExpired, TypeError, ValueError):
            version = ()
        if version < (1, 10, 0):
            raise ValueError("AWS deployment requires Terraform 1.10 or newer for S3 lockfile state locking.")

    def _cleanup_expired(self):
        for identifier in self.store.expire_due():
            if re.fullmatch(r"[0-9a-f]{32}", identifier):
                shutil.rmtree(self.root / identifier, ignore_errors=True)

    def create_plan(self, run_id: str, body: dict) -> dict:
        self._cleanup_expired()
        if type(body) is not dict or set(body) - {"expected_run_version", "expected_account_id", "variables"}:
            raise RequestError(400, "INVALID_DEPLOYMENT_INPUT", "Invalid deployment request.")
        expected_version = body.get("expected_run_version")
        account_id = body.get("expected_account_id")
        variables = body.get("variables", {})
        if type(expected_version) is not int or expected_version < 1 or type(account_id) is not str or not ACCOUNT_ID.fullmatch(account_id):
            raise RequestError(400, "INVALID_DEPLOYMENT_INPUT", "Provide the current run version and a 12-digit AWS account ID.")
        if account_id not in self.allowed_accounts:
            raise RequestError(403, "AWS_ACCOUNT_NOT_ALLOWED", "The requested AWS account is not enabled for deployment.")
        if type(variables) is not dict or len(variables) > 20 or any(
            type(key) is not str or not VARIABLE_NAME.fullmatch(key) or type(value) is not str or len(value) > 4096
            for key, value in variables.items()
        ):
            raise RequestError(400, "INVALID_DEPLOYMENT_INPUT", "Terraform variables must be a small object of string values.")
        run = self.run_store.get(run_id)
        if run.get("run_version") != expected_version:
            raise RequestError(409, "STALE_RUN", "Reload the completed run before creating a deployment plan.")
        source, region, declared_variables = self._verified_source(run)
        if not set(variables) <= declared_variables:
            raise RequestError(400, "INVALID_DEPLOYMENT_INPUT", "A supplied variable is not declared by this Terraform artifact.")
        value, created = self.store.create(run_id, account_id)
        if created:
            self.executor.submit(self._plan, value["deployment_id"], source, region, dict(variables))
        return self.snapshot(value)

    def approve(self, identifier: str, body: dict) -> dict:
        if type(body) is not dict or set(body) != {"expected_version", "plan_sha256", "confirmation"}:
            raise RequestError(400, "INVALID_DEPLOYMENT_APPROVAL", "Provide the current version, plan hash and APPLY confirmation.")
        version, digest, confirmation = body["expected_version"], body["plan_sha256"], body["confirmation"]
        if type(version) is not int or version < 1 or type(digest) is not str or not re.fullmatch(r"[a-f0-9]{64}", digest) or confirmation != "APPLY":
            raise RequestError(400, "INVALID_DEPLOYMENT_APPROVAL", "The explicit APPLY confirmation or plan hash is invalid.")
        try:
            value = self.store.approve(identifier, version, digest)
        except RequestError as error:
            if error.code == "PLAN_EXPIRED" and re.fullmatch(r"[0-9a-f]{32}", identifier):
                shutil.rmtree(self.root / identifier, ignore_errors=True)
            raise
        try:
            self.executor.submit(self._apply, identifier)
        except RuntimeError:
            self.store.update(identifier, "APPLYING", "RECONCILIATION_REQUIRED", error={
                "code": "APPLY_NOT_SCHEDULED", "message": "Apply could not be scheduled. Inspect AWS and remote state before retrying."
            })
            raise RequestError(503, "APPLY_NOT_SCHEDULED", "Inspect AWS and remote state before retrying.") from None
        return self.snapshot(value)

    def get(self, identifier: str) -> dict:
        self._cleanup_expired()
        return self.snapshot(self.store.get(identifier))

    @staticmethod
    def snapshot(value: dict) -> dict:
        allowed = ("deployment_id", "run_id", "run_version", "status", "expected_account_id", "account_id",
                   "region", "plan_sha256", "plan_expires_at", "actions", "action_counts", "error", "created_at", "updated_at")
        return {key: value[key] for key in allowed if key in value}

    def _verified_source(self, run: dict) -> tuple[str, str, set[str]]:
        files = run.get("files") or {}
        source = files.get(FILE_NAME)
        report = run.get("report") or {}
        try:
            manifest = json.loads(files.get("manifest.json", "{}"))
            document = load_hcl(source) if type(source) is str else None
        except (TypeError, ValueError, KeyError):
            document = None
            manifest = {}
        if (run.get("status") != "SUCCEEDED" or document is None or report.get("profile") != "terraform"
                or manifest.get("profile") != "terraform"):
            raise RequestError(409, "RUN_NOT_DEPLOYABLE", "Only completed runs that passed the Terraform validation profile can be deployed.")
        if FILE_NAME not in files or ".terraform.lock.hcl" not in files:
            raise RequestError(409, "RUN_NOT_DEPLOYABLE", "The validated Terraform artifact or provider lockfile is missing.")
        artifact_hashes = manifest.get("artifacts", {})
        if (report.get("candidate_sha256") != sha256(source) or manifest.get("candidate_sha256") != sha256(source)
                or artifact_hashes.get(FILE_NAME, {}).get("sha256") != sha256(source)):
            raise RequestError(409, "ARTIFACT_HASH_MISMATCH", "The Terraform artifact no longer matches its validation evidence.")
        lockfile = files[".terraform.lock.hcl"]
        if (artifact_hashes.get(".terraform.lock.hcl", {}).get("sha256") != sha256(lockfile)
                or self.lockfile.read_text(encoding="utf-8") != lockfile):
            raise RequestError(409, "LOCKFILE_MISMATCH", "The validated provider lockfile differs from the server configuration.")
        required = [check for check in report.get("checks", []) if check.get("required")]
        required_by_id = {check.get("id"): check.get("status") for check in required}
        if (not required or any(check.get("status") != "PASS" for check in required)
                or required_by_id.get("terraform.init") != "PASS"
                or required_by_id.get("terraform.validate") != "PASS"):
            raise RequestError(409, "RUN_NOT_DEPLOYABLE", "Every required Terraform and intent check must pass before deployment.")
        providers = document.get("provider", {}).get("aws", {})
        region = providers.get("region") if isinstance(providers, dict) else None
        if type(region) is not str or not re.fullmatch(r"[a-z]{2}(?:-gov)?-[a-z]+-\d", region):
            raise RequestError(409, "RUN_NOT_DEPLOYABLE", "The Terraform artifact does not select one supported AWS region.")
        declared = set(document.get("variable", {}))
        return source, region, declared

    def _identity(self, account_id: str):
        try:
            import boto3
        except ImportError:
            raise RuntimeError("Install the deployment extra with boto3 before enabling AWS deployment.") from None
        session = boto3.Session()
        sts = session.client("sts", region_name=self.backend_region)
        actual = sts.get_caller_identity().get("Account")
        if actual != account_id or actual not in self.allowed_accounts:
            raise RuntimeError("The AWS credential identity does not match the configured deployment account.")
        s3 = session.client("s3", region_name=self.backend_region)
        versioning = s3.get_bucket_versioning(Bucket=self.backend_bucket, ExpectedBucketOwner=actual)
        if versioning.get("Status") != "Enabled":
            raise RuntimeError("The Terraform state bucket must have S3 versioning enabled.")
        location = s3.get_bucket_location(Bucket=self.backend_bucket, ExpectedBucketOwner=actual).get("LocationConstraint")
        bucket_region = location or "us-east-1"
        if bucket_region != self.backend_region:
            raise RuntimeError("The Terraform state bucket is not in the configured state region.")
        public_access = s3.get_public_access_block(Bucket=self.backend_bucket, ExpectedBucketOwner=actual).get("PublicAccessBlockConfiguration", {})
        required_public_flags = ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")
        if not all(public_access.get(flag) is True for flag in required_public_flags):
            raise RuntimeError("All four S3 Block Public Access settings must be enabled on the Terraform state bucket.")

    def _workspace(self, deployment_id: str) -> Path:
        root = (self.root / deployment_id).resolve()
        if root.parent != self.root:
            raise RuntimeError("Invalid deployment workspace path.")
        root.mkdir(mode=0o700, parents=False, exist_ok=False)
        root.chmod(stat.S_IRWXU)
        return root

    @staticmethod
    def _write_private(path: Path, content: str | bytes):
        payload = content.encode() if isinstance(content, str) else content
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)

    def _environment(self, config: Path) -> dict[str, str]:
        passthrough = {"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
                       "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"}
        env = {key: value for key, value in os.environ.items()
               if key.startswith("AWS_") or key in passthrough}
        env.update(HOME=os.getenv("HOME", "/tmp"), PATH=os.defpath, TF_IN_AUTOMATION="1", TF_INPUT="0",
                   TF_CLI_CONFIG_FILE=str(config), CHECKPOINT_DISABLE="1")
        return env

    def _cli_config(self, workspace: Path) -> Path:
        path = workspace / "terraform.rc"
        content = ("disable_checkpoint = true\nprovider_installation {\n  filesystem_mirror {\n"
                   f"    path = {json.dumps(str(self.mirror))}\n"
                   '    include = ["registry.terraform.io/hashicorp/aws"]\n  }\n}\n')
        self._write_private(path, content)
        return path

    def _run(self, args: list[str], workspace: Path, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess:
        return subprocess.run([self.terraform, *args], cwd=workspace, env=env, capture_output=True,
                              timeout=timeout, check=False)

    def _plan(self, identifier: str, source: str, region: str, variables: dict[str, str]):
        value = self.store.get(identifier)
        workspace = None
        try:
            self._identity(value["expected_account_id"])
            workspace = self._workspace(identifier)
            self._write_private(workspace / FILE_NAME, source)
            self._write_private(workspace / ".terraform.lock.hcl", self.lockfile.read_bytes())
            self._write_private(workspace / "backend.tf", 'terraform { backend "s3" {} }\n')
            config = self._cli_config(workspace)
            state_key = "/".join(part for part in (self.backend_prefix, value["expected_account_id"],
                                                        value["run_id"], "terraform.tfstate") if part)
            backend_args = [
                f"-backend-config=bucket={self.backend_bucket}", f"-backend-config=key={state_key}",
                f"-backend-config=region={self.backend_region}", f"-backend-config=expected_bucket_owner={value['expected_account_id']}",
                "-backend-config=encrypt=true", "-backend-config=use_lockfile=true",
            ]
            env = self._environment(config)
            init = self._run(["init", "-input=false", "-lockfile=readonly", "-no-color", *backend_args],
                             workspace, env, self.plan_timeout)
            if init.returncode != 0:
                raise RuntimeError("Terraform initialization failed. Check the configured state bucket, provider mirror and IAM permissions.")
            variables_file = workspace / "terraform.tfvars.json"
            if variables:
                self._write_private(variables_file, json.dumps(variables, sort_keys=True))
            plan_args = ["plan", "-input=false", "-no-color", "-lock-timeout=5m", "-detailed-exitcode", "-out=terraform.tfplan"]
            if variables:
                plan_args.append("-var-file=terraform.tfvars.json")
            planned = self._run(plan_args, workspace, env, self.plan_timeout)
            try:
                variables_file.unlink(missing_ok=True)
            except OSError:
                pass
            if planned.returncode not in {0, 2}:
                raise RuntimeError("Terraform plan failed. Check the AWS permissions and required input variables.")
            shown = self._run(["show", "-json", "terraform.tfplan"], workspace, env, 60)
            if shown.returncode != 0:
                raise RuntimeError("Terraform could not summarize its saved plan.")
            summary = self._summarize(shown.stdout)
            plan_path = workspace / "terraform.tfplan"
            digest = hashlib.sha256(plan_path.read_bytes()).hexdigest()
            expires = (datetime.now(timezone.utc) + self.plan_ttl).isoformat()
            status = "AWAITING_APPROVAL" if summary["actions"] else "NO_CHANGES"
            updated = self.store.update(identifier, "PLANNING", status, account_id=value["expected_account_id"],
                                        region=region, plan_sha256=digest, plan_expires_at=expires,
                                        actions=summary["actions"], action_counts=summary["action_counts"])
            if not updated or status == "NO_CHANGES":
                shutil.rmtree(workspace, ignore_errors=True)
        except Exception as error:
            if workspace:
                shutil.rmtree(workspace, ignore_errors=True)
            self.store.update(identifier, "PLANNING", "FAILED", error={
                "code": "PLAN_FAILED", "message": str(error) if isinstance(error, RuntimeError) else "Terraform planning failed. Check server configuration and logs.",
            })

    @staticmethod
    def _summarize(payload: bytes) -> dict:
        try:
            plan = json.loads(payload)
            changes = plan.get("resource_changes", [])
            actions, counts = [], {"create": 0, "update": 0, "delete": 0, "replace": 0, "read": 0}
            for item in changes[:100]:
                change = item.get("change", {})
                verbs = change.get("actions", [])
                if not isinstance(verbs, list) or not all(type(verb) is str for verb in verbs):
                    continue
                if verbs == ["no-op"]:
                    continue
                if verbs == ["read"]:
                    counts["read"] += 1
                elif verbs == ["create"]:
                    counts["create"] += 1
                elif verbs == ["update"]:
                    counts["update"] += 1
                elif verbs == ["delete"]:
                    counts["delete"] += 1
                elif set(verbs) == {"delete", "create"}:
                    counts["replace"] += 1
                actions.append({"address": str(item.get("address", "unknown"))[:256], "actions": verbs})
            if len(changes) > 100:
                actions.append({"address": "additional resources omitted", "actions": []})
            return {"actions": actions, "action_counts": counts}
        except (AttributeError, TypeError, ValueError):
            raise RuntimeError("Terraform returned an invalid plan summary.") from None

    def _apply(self, identifier: str):
        value = self.store.get(identifier)
        workspace = (self.root / identifier).resolve()
        try:
            if workspace.parent != self.root:
                raise RuntimeError("Invalid deployment workspace path.")
            plan_path = workspace / "terraform.tfplan"
            if not plan_path.is_file() or hashlib.sha256(plan_path.read_bytes()).hexdigest() != value.get("plan_sha256"):
                raise RuntimeError("The saved plan is missing or has changed. Create a fresh plan.")
            expiry = datetime.fromisoformat(value["plan_expires_at"])
            if expiry <= datetime.now(timezone.utc):
                self.store.update(identifier, "APPLYING", "EXPIRED", error={
                    "code": "PLAN_EXPIRED", "message": "The saved plan expired before apply. Create a fresh plan."
                })
                shutil.rmtree(workspace, ignore_errors=True)
                return
            self._identity(value["expected_account_id"])
            config = workspace / "terraform.rc"
            completed = self._run(["apply", "-input=false", "-no-color", str(plan_path)], workspace,
                                  self._environment(config), self.apply_timeout)
            if completed.returncode != 0:
                self.store.update(identifier, "APPLYING", "APPLY_FAILED", error={
                    "code": "TERRAFORM_APPLY_FAILED",
                    "message": "Terraform apply failed. Inspect AWS and remote state before creating another plan.",
                })
                shutil.rmtree(workspace, ignore_errors=True)
                return
            self.store.update(identifier, "APPLYING", "APPLIED")
            shutil.rmtree(workspace, ignore_errors=True)
        except Exception as error:
            self.store.update(identifier, "APPLYING", "APPLY_FAILED", error={
                "code": "APPLY_FAILED", "message": str(error) if isinstance(error, RuntimeError) else "Terraform apply failed. Inspect AWS and remote state before creating another plan.",
            })
            shutil.rmtree(workspace, ignore_errors=True)


def add_deployment_routes(app, deployment: DeploymentService | None):
    from fastapi import Path, Request
    from fastapi.concurrency import run_in_threadpool
    from typing import Annotated
    from .api import read_submission

    DeploymentID = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
    RunID = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]

    def require_deployment() -> DeploymentService:
        if deployment is None:
            raise RequestError(503, "DEPLOYMENT_DISABLED", "AWS deployment is disabled in this engine.")
        return deployment

    @app.get("/api/v1/deployments/config", tags=["Deployments"])
    def deployment_configuration():
        return {"enabled": deployment is not None, "approval_required": True,
                "state_backend": "s3" if deployment else None}

    @app.post("/api/v1/runs/{run_id}/deployments", status_code=202, tags=["Deployments"])
    async def create_deployment(run_id: RunID, request: Request):
        body, _key = await read_submission(request)
        return await run_in_threadpool(require_deployment().create_plan, run_id, body)

    @app.get("/api/v1/deployments/{deployment_id}", tags=["Deployments"])
    def get_deployment(deployment_id: DeploymentID):
        return require_deployment().get(deployment_id)

    @app.post("/api/v1/deployments/{deployment_id}/apply", status_code=202, tags=["Deployments"])
    async def apply_deployment(deployment_id: DeploymentID, request: Request):
        body, _key = await read_submission(request)
        return await run_in_threadpool(require_deployment().approve, deployment_id, body)

