"""Apply ordered engine migrations with a separate schema owner."""
import os

from .storage import driver

MIGRATIONS = ("""
CREATE TABLE runs (id text PRIMARY KEY, payload text NOT NULL);
CREATE TABLE idempotency (
    scope text NOT NULL, key text NOT NULL, body_sha text NOT NULL, response text NOT NULL,
    PRIMARY KEY (scope, key)
);
CREATE TABLE run_trace_links (
    run_id text NOT NULL, job integer NOT NULL, payload text NOT NULL,
    PRIMARY KEY (run_id, job)
);
CREATE TABLE run_execution (
    run_id text PRIMARY KEY, job integer NOT NULL, owner text,
    lease_until double precision NOT NULL, payload text NOT NULL
);
CREATE TABLE projects (
    id text PRIMARY KEY, owner text NOT NULL, name text NOT NULL,
    latest_revision integer NOT NULL, created_at text NOT NULL
);
CREATE TABLE project_revisions (
    project_id text NOT NULL REFERENCES projects(id), number integer NOT NULL,
    content_hash text NOT NULL, created_at text NOT NULL, payload text NOT NULL,
    PRIMARY KEY (project_id, number)
);
CREATE TABLE project_commands (
    scope text NOT NULL, key text NOT NULL, digest text NOT NULL, response text NOT NULL,
    PRIMARY KEY (scope, key)
);
CREATE TABLE monthly_cost_estimates (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, run_id text NOT NULL,
    source_sha256 text NOT NULL, request_key text NOT NULL, request_hash text NOT NULL,
    result text NOT NULL, UNIQUE(run_id, request_key)
);
CREATE TABLE deployments (id text PRIMARY KEY, run_id text NOT NULL, payload text NOT NULL);
CREATE INDEX deployments_run_id ON deployments(run_id);
""",)


def migrate(dsn, *, require_tls=True):
    psycopg = driver(dsn, require_tls)
    try:
        with psycopg.connect(dsn, connect_timeout=5) as db:
            db.execute("SELECT pg_advisory_xact_lock(728164231)")
            db.execute("CREATE TABLE IF NOT EXISTS engine_schema (version integer PRIMARY KEY)")
            versions = db.execute("SELECT version FROM engine_schema ORDER BY version").fetchall()
            if versions != [(i + 1,) for i in range(len(versions))] or len(versions) > len(MIGRATIONS):
                raise ValueError("Unexpected engine migration history.")
            for index in range(len(versions), len(MIGRATIONS)):
                db.execute(MIGRATIONS[index])
                db.execute("INSERT INTO engine_schema VALUES (%s)", (index + 1,))
    except psycopg.Error:
        raise ValueError("Engine migration failed. Check database access and schema.") from None


if __name__ == "__main__":
    migrate(os.environ["IAC_MIGRATION_DATABASE_URL"],
            require_tls=os.getenv("IAC_ENVIRONMENT") != "local")
