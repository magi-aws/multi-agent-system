"""Immutable monthly scenarios stored separately from the infrastructure run/version."""

from datetime import datetime, timezone
import hashlib
import json
import uuid

from ..storage import Postgres, connect
from ..hcl import load_hcl
from ..service import RequestError
from .aws import estimate_configured
from .planning import DEFAULT_USAGE, plan_cost
from ..tracing import observe


class CostRepository:
    def __init__(self, path):
        self.path = path
        if isinstance(path, Postgres):
            return
        with connect(path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS monthly_cost_estimates (
                id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, source_sha256 TEXT NOT NULL,
                request_key TEXT NOT NULL, request_hash TEXT NOT NULL, result TEXT NOT NULL,
                UNIQUE(run_id, request_key))""")

    def latest(self, run_id, digest):
        with connect(self.path) as db:
            row = db.execute("SELECT result FROM monthly_cost_estimates WHERE run_id=? AND source_sha256=? ORDER BY id DESC LIMIT 1",
                             (run_id, digest)).fetchone()
        return json.loads(row[0]) if row else None

    def last_usage(self, run_id):
        """The usage this person last saved for the run, whatever the code looked like then."""
        with connect(self.path) as db:
            row = db.execute("SELECT result FROM monthly_cost_estimates WHERE run_id=? ORDER BY id DESC LIMIT 1",
                             (run_id,)).fetchone()
        return json.loads(row[0])["usage"] if row else None

    def replay(self, run_id, key, digest):
        with connect(self.path) as db:
            row = db.execute("SELECT request_hash,result FROM monthly_cost_estimates WHERE run_id=? AND request_key=?",
                             (run_id, key)).fetchone()
        if row and row[0] != digest:
            raise RequestError(409, "IDEMPOTENCY_CONFLICT", "This cost request key was already used for different usage.")
        return json.loads(row[1]) if row else None

    def save(self, run_id, key, digest, result):
        with connect(self.path) as db:
            db.execute("INSERT INTO monthly_cost_estimates(run_id,source_sha256,request_key,request_hash,result) VALUES(?,?,?,?,?) "
                       "ON CONFLICT(run_id,request_key) DO NOTHING",
                       (run_id, result["source_sha256"], key, digest, json.dumps(result)))
        return self.replay(run_id, key, digest)


class MonthlyCostService:
    def __init__(self, store, repository, estimator=estimate_configured):
        self.store, self.repository, self.estimator = store, repository, estimator

    def _source(self, run_id):
        run = self.store.get(run_id)
        if run["status"] != "SUCCEEDED" or "main.tf" not in run.get("files", {}):
            raise RequestError(409, "COST_NOT_READY", "Monthly cost estimates require a completed Terraform run.")
        if (run.get("requirements") or {}).get("profile") == "blueprint" and "monthly-cost.json" not in run["files"]:
            raise RequestError(409, "COST_UNAVAILABLE", "Monthly cost is not available for this package.")
        source = run["files"]["main.tf"]
        return run, source, hashlib.sha256(source.encode()).hexdigest()

    def get(self, run_id):
        run, source, digest = self._source(run_id)
        saved = self.repository.latest(run_id, digest)
        if saved:
            return saved
        published = json.loads(run["files"].get("monthly-cost.json", "null"))
        usage = self.repository.last_usage(run_id)
        if published and usage is None and (published["status"] != "NOT_ESTIMATED" or "previous_requirements" not in run):
            return published
        plan = plan_cost(load_hcl(source), usage or (published or {}).get("usage") or DEFAULT_USAGE, digest)
        # A saved edit rewrites the code without pricing it, so price the new code with the usage already chosen.
        return self.estimator(plan) if published else plan

    @observe('pricing.calculate', 'tool')
    def calculate(self, run_id, body, key=None):
        if not isinstance(body, dict) or set(body) != {"usage"}:
            raise RequestError(400, "INVALID_COST_USAGE", "Body must contain only usage.")
        _, source, digest = self._source(run_id)
        try:
            plan = plan_cost(load_hcl(source), body["usage"], digest)
        except ValueError as error:
            raise RequestError(400, "INVALID_COST_USAGE", str(error)) from None
        request_hash = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        key = key or uuid.uuid4().hex
        replay = self.repository.replay(run_id, key, request_hash)
        if replay:
            return replay
        result = plan if plan.get("llmops") else self.estimator(plan)
        result.setdefault("estimated_at", datetime.now(timezone.utc).isoformat())
        return self.repository.save(run_id, key, request_hash, result)
