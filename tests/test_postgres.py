"""Run the repository contracts again on PostgreSQL, plus real process and network faults."""
from contextlib import closing
import multiprocessing
import os
import time
import unittest
import uuid

import test_costs
import test_deployment
import test_edits
import test_execution
import test_projects
import test_system
from iac_agent.budget import Budget
from iac_agent.contracts import RequestError
from iac_agent.migrate import migrate
from iac_agent.repository import RunStore
from iac_agent.service import RunService
from iac_agent.storage import Postgres
from iac_agent.workflow import Workflow

DSN = os.getenv("IAC_TEST_POSTGRES_URL")


@unittest.skipUnless(DSN, "Set IAC_TEST_POSTGRES_URL to a disposable PostgreSQL database")
class Database(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql

        schema = "engine_" + uuid.uuid4().hex
        db = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(db.close)
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(db.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        self.dsn = psycopg.conninfo.make_conninfo(DSN, options="-csearch_path=" + schema)
        migrate(self.dsn, require_tls=False)
        self.database = Postgres(self.dsn)
        self.addCleanup(self.database.close)
        super().setUp()


class ApiTests(Database, test_system.APITests):
    pass


class ProjectApiTests(Database, test_projects.ProjectAPITests):
    pass


class ProjectTests(Database, test_projects.ProjectRevisionTests):
    pass


class ExecutionTests(Database, test_execution.ExecutionTests):
    pass


class DeploymentTests(Database, test_deployment.DeploymentStoreTests):
    pass


class CostTests(Database, test_costs.CostServiceTests):
    pass


class EditTests(Database, test_edits.EditTests):
    pass


class WebsiteTests(Database, test_edits.WebsiteEditTests):
    pass


def worker(dsn, barrier, results):
    with closing(RunStore(Postgres(dsn))) as store:
        barrier.wait(timeout=15)
        receipt, created = store.create(test_execution.REQUEST, "same")
        claim = store.claim_job(receipt["run_id"], 1, uuid.uuid4().hex, 30, Budget().snapshot())
        results.put((receipt, created, claim is not None))


def interrupted(dsn, ready):
    store = RunStore(Postgres(dsn))
    workflow = Workflow()

    def stop(state):
        ready.set()
        time.sleep(60)

    workflow._nodes["write_and_check"] = stop
    RunService(store, workflow)


class FaultTests(Database):
    def test_repeat_migration_and_tls_guard(self):
        migrate(self.dsn, require_tls=False)
        for dsn in ("host=db user=engine sslmode=require", "host=db user=engine sslmode=verify-full",
                    "host=db user=postgres sslmode=verify-full sslrootcert=ca"):
            with self.assertRaises(ValueError):
                Postgres(dsn, require_tls=True)
        with self.assertRaises(ValueError) as failure:
            Postgres("host=127.0.0.1 port=1 password=private-test-value")
        self.assertNotIn("private-test-value", str(failure.exception))

    def test_concurrent_processes_and_immutable_receipt(self):
        ctx = multiprocessing.get_context("spawn")
        barrier, results = ctx.Barrier(2), ctx.Queue()
        processes = [ctx.Process(target=worker, args=(self.dsn, barrier, results)) for _ in range(2)]
        for process in processes:
            process.start()
            self.addCleanup(process.join, 5)
            self.addCleanup(process.kill)
        rows = [results.get(timeout=20) for _ in processes]
        for process in processes:
            process.join(5)
            self.assertEqual(0, process.exitcode)
        self.assertEqual(rows[0][0], rows[1][0])
        self.assertEqual(1, sum(row[1] for row in rows))
        self.assertEqual(1, sum(row[2] for row in rows))
        store = RunStore(self.database)
        receipt = rows[0][0]
        store.update(receipt["run_id"], 1, {"status": "DESIGN"})
        self.assertEqual((receipt, False), store.create(test_execution.REQUEST, "same"))
        with self.assertRaises(RequestError) as error:
            store.create("different", "same")
        self.assertEqual(409, error.exception.status)

    def test_kill_and_restart_from_persisted_checkpoint(self):
        store = RunStore(self.database)
        identifier = store.create(test_execution.REQUEST, "restart")[0]["run_id"]
        ctx = multiprocessing.get_context("spawn")
        ready = ctx.Event()
        child = ctx.Process(target=interrupted, args=(self.dsn, ready))
        child.start()
        try:
            self.assertTrue(ready.wait(12))
        finally:
            child.kill()
            child.join(5)
        self.assertEqual("write_and_check", store.get(identifier)["execution"]["checkpoint_stage"])
        with store._write(identifier) as db:
            db.execute("UPDATE run_execution SET lease_until=0")
        workflow = Workflow()
        workflow._nodes["plan"] = lambda state: self.fail("planner repeated")
        with closing(RunService(store, workflow)):
            deadline = time.monotonic() + 5
            while store.unfinished() and time.monotonic() < deadline:
                time.sleep(.03)
            self.assertEqual("SUCCEEDED", store.get(identifier)["status"])

    def test_bounded_pool_rollback_and_reconnect(self):
        import psycopg
        with closing(Postgres(self.dsn, size=1, timeout=.05)) as database:
            store = RunStore(database)
            with self.assertRaises(RequestError) as failure:
                with database.connection() as db:
                    db.execute("INSERT INTO runs VALUES ('rollback', '{}')")
                    store.unfinished()
            self.assertEqual("STORAGE_BUSY", failure.exception.code)
            self.assertEqual([], store.unfinished())
            with database.connection() as db:
                pid = db.execute("SELECT pg_backend_pid()").fetchone()[0]
            with psycopg.connect(self.dsn) as killer:
                self.assertTrue(killer.execute("SELECT pg_terminate_backend(%s, 2000)", (pid,)).fetchone()[0])
            receipt, _ = store.create(test_execution.REQUEST, "recovered")
            self.assertEqual(receipt["run_id"], store.create_receipt("recovered")["run_id"])
