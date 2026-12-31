"""One connection per operation. PostgreSQL workers share a bounded pool per engine."""
from contextlib import closing, contextmanager
import os
from queue import Empty, LifoQueue
import sqlite3
from time import time

from .contracts import RequestError


def configured_database(path):
    dsn = os.getenv("IAC_ENGINE_DATABASE_URL", "").strip()
    managed = os.getenv("IAC_ENVIRONMENT") in {"staging", "production"}
    if managed and not dsn:
        raise ValueError("IAC_ENGINE_DATABASE_URL is required.")
    return Postgres(dsn, require_tls=managed) if dsn else path


def driver(dsn, require_tls):
    try:
        import psycopg
    except ImportError:
        raise ValueError("Install the engine postgres extra.") from None
    try:
        options = psycopg.conninfo.conninfo_to_dict(dsn)
    except psycopg.Error:
        raise ValueError("Invalid PostgreSQL settings.") from None
    if require_tls and (options.get("sslmode") != "verify-full" or not options.get("sslrootcert")
                        or not options.get("host") or "/" in options["host"]
                        or not options.get("user") or options["user"] in {"postgres", "magiadmin"}):
        raise ValueError("A dedicated PostgreSQL role, DNS host and verified TLS are required.")
    return psycopg


class Connection:
    def __init__(self, db):
        self.db = db

    def execute(self, query, parameters=()):
        return self.db.execute(query.replace("?", "%s"), parameters)


class Postgres:
    def __init__(self, dsn, *, require_tls=False, size=8, timeout=3):
        if size < 1 or timeout <= 0:
            raise ValueError("Invalid PostgreSQL pool limits.")
        self.driver = driver(dsn, require_tls)
        self.dsn, self.timeout = dsn, timeout
        self.pool = LifoQueue(size)
        for _ in range(size):
            self.pool.put(None)
        try:
            with self.connection() as db:
                from .migrate import MIGRATIONS
                versions = db.execute("SELECT version FROM engine_schema ORDER BY version").fetchall()
                if versions != [(i + 1,) for i in range(len(MIGRATIONS))]:
                    raise ValueError("Unsupported engine schema version.")
        except (RequestError, ValueError):
            self.close()
            raise ValueError("Engine database unavailable or migration required.") from None

    @contextmanager
    def connection(self, key=None, named=False):
        try:
            db = self.pool.get(timeout=self.timeout)
        except Empty:
            raise RequestError(503, "STORAGE_BUSY", "Engine storage is busy.") from None
        try:
            if db and not db.closed:
                try:
                    db.execute("SELECT 1")
                except self.driver.Error:
                    db.close()
            if db is None or db.closed:
                db = self.driver.connect(self.dsn, autocommit=True, connect_timeout=5)
            db.row_factory = self.driver.rows.dict_row if named else self.driver.rows.tuple_row
            with db.transaction():
                if key is not None:
                    # Lock even absent rows (first claim or first idempotent submission).
                    db.execute("SET LOCAL lock_timeout = '5s'")
                    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))
                yield Connection(db)
        except self.driver.Error:
            if db is not None:
                db.close()
            # Never retry an ambiguous commit or propagate connection details.
            raise RequestError(503, "STORAGE_UNAVAILABLE", "Engine storage is unavailable.") from None
        finally:
            self.pool.put(db)

    def close(self):
        while True:
            try:
                db = self.pool.get_nowait()
            except Empty:
                return
            if db is not None:
                db.close()


@contextmanager
def connect(database, key=None, *, named=False):
    if isinstance(database, Postgres):
        with database.connection(key, named) as db:
            yield db
        return
    with closing(sqlite3.connect(database, timeout=15)) as db, db:
        if named:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
        if key is not None:
            db.execute("BEGIN IMMEDIATE")
        yield db


def now(db):
    # Lease deadlines must agree even if two engine hosts have different clocks.
    if isinstance(db, Connection):
        return db.execute("SELECT extract(epoch FROM clock_timestamp())::float8").fetchone()[0]
    return time()
