"""Transactional persistence and idempotency for generation runs."""

import hashlib
import json
from pathlib import Path
import uuid

from .storage import Postgres, connect, now
from .conversation import conversation
from .choices import resolve_answer
from .contracts import MAX_ANSWERS, TERMINAL, RequestError, snapshot, submission


def _encode(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


class RunStore:
    def __init__(self, path):
        if isinstance(path, Postgres):
            self.path = path
            return
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS idempotency (
                    scope TEXT NOT NULL,
                    key TEXT NOT NULL,
                    body_sha TEXT NOT NULL,
                    response TEXT NOT NULL,
                    PRIMARY KEY (scope, key)
                );
                CREATE TABLE IF NOT EXISTS run_trace_links (
                    run_id TEXT NOT NULL,
                    job INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (run_id, job)
                );
                CREATE TABLE IF NOT EXISTS run_execution (
                    run_id TEXT PRIMARY KEY, job INTEGER NOT NULL, owner TEXT,
                    lease_until REAL NOT NULL, payload TEXT NOT NULL
                );
            """)

    @property
    def storage_label(self):
        return "postgresql" if isinstance(self.path, Postgres) else "sqlite"

    def close(self):
        if isinstance(self.path, Postgres):
            self.path.close()

    def delete(self, run_id):
        with self._write(run_id) as conn:
            row = conn.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
            if row and json.loads(row[0])["status"] not in TERMINAL | {"WAITING_FOR_INPUT"}:
                raise RequestError(409, "RUN_IN_PROGRESS", "Wait for generation to finish.")
            for table in ("monthly_cost_estimates", "run_trace_links", "run_execution"):
                if table == "monthly_cost_estimates" and not isinstance(self.path, Postgres) and not conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone():
                    continue
                conn.execute(f"DELETE FROM {table} WHERE run_id=?", (run_id,))
            reference = "response::jsonb ->> 'run_id'" if isinstance(self.path, Postgres) else "json_extract(response, '$.run_id')"
            conn.execute(f"DELETE FROM idempotency WHERE {reference}=?", (run_id,))
            conn.execute("DELETE FROM runs WHERE id=?", (run_id,))

    def trace_link(self, run_id, job, value=None):
        """IDs only; separate metadata must not change a run's optimistic version."""
        with self._connect() as conn:
            if value:
                conn.execute('INSERT INTO run_trace_links VALUES (?, ?, ?) '
                             'ON CONFLICT(run_id,job) DO UPDATE SET payload=excluded.payload',
                             (run_id, job, _encode(value)))
            row = conn.execute('SELECT payload FROM run_trace_links WHERE run_id=? AND job=?',
                               (run_id, job)).fetchone()
            return json.loads(row[0]) if row else {}

    def _connect(self):
        return connect(self.path)

    def _write(self, run_id=""):
        return connect(self.path, "run:" + run_id)

    @staticmethod
    def _read(conn, run_id):
        row = conn.execute(
            "SELECT payload FROM runs WHERE id = ?", (run_id,)
        ).fetchone()
        if not row:
            raise RequestError(404, "RUN_NOT_FOUND", "Không tìm thấy run.")
        return json.loads(row[0])

    @staticmethod
    def _save(conn, run):
        conn.execute(
            "UPDATE runs SET payload = ? WHERE id = ?", (_encode(run), run["run_id"])
        )

    def get(self, run_id):
        with self._connect() as conn:
            run = self._read(conn, run_id)
            row = conn.execute('SELECT job,payload FROM run_execution WHERE run_id=?', (run_id,)).fetchone()
            if row:
                execution = json.loads(row[1])
                run['execution'] = {'job': row[0], 'budget': execution.get('budget'),
                                    'checkpoint_stage': (execution.get('checkpoint') or {}).get('stage')}
            return run

    def claim_job(self, run_id, job, owner, seconds, initial_budget):
        with self._write(run_id) as conn:
            run = self._read(conn, run_id)
            if run['job'] != job or run['status'] in TERMINAL | {'WAITING_FOR_INPUT'}:
                return None
            row = conn.execute('SELECT job,owner,lease_until,payload FROM run_execution WHERE run_id=?', (run_id,)).fetchone()
            timestamp = now(conn)
            if row and row[0] == job and row[1] and row[2] > timestamp:
                return None
            value = json.loads(row[3]) if row else {'budget': initial_budget, 'budget_saved_at': timestamp}
            if row and row[0] == job and row[1]:
                # Charge the uncertain interval of an abandoned attempt conservatively.
                # A restart must not turn time after its last checkpoint into free runtime.
                uncertain = max(0, min(timestamp, row[2]) - value.get('budget_saved_at', timestamp))
                value['budget']['used']['seconds'] += uncertain
                value['budget_saved_at'] = timestamp
            if row and row[0] != job:
                value.pop('checkpoint', None)
            conn.execute('INSERT INTO run_execution VALUES(?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET '
                         'job=excluded.job,owner=excluded.owner,lease_until=excluded.lease_until,payload=excluded.payload',
                         (run_id, job, owner, timestamp + seconds, _encode(value)))
            return value

    def renew_job(self, run_id, job, owner, seconds):
        with self._write(run_id) as conn:
            timestamp = now(conn)
            return conn.execute('UPDATE run_execution SET lease_until=? WHERE run_id=? AND job=? AND owner=? AND lease_until>?',
                                (timestamp + seconds, run_id, job, owner, timestamp)).rowcount == 1

    def save_execution(self, run_id, job, owner, **changes):
        from .llm.contracts import AgentError
        with self._write(run_id) as conn:
            row = conn.execute('SELECT payload FROM run_execution WHERE run_id=? AND job=? AND owner=? AND lease_until>?',
                               (run_id, job, owner, now(conn))).fetchone()
            if not row:
                raise AgentError('JOB_LEASE_LOST', 'Job ownership expired; no further operation was authorized.')
            value = {**json.loads(row[0]), **changes}
            if 'budget' in changes:
                value['budget_saved_at'] = now(conn)
            conn.execute('UPDATE run_execution SET payload=? WHERE run_id=?', (_encode(value), run_id))

    def release_job(self, run_id, job, owner):
        with self._write(run_id) as conn:
            conn.execute('UPDATE run_execution SET owner=NULL,lease_until=0 WHERE run_id=? AND job=? AND owner=?',
                         (run_id, job, owner))

    def unfinished(self):
        with self._connect() as conn:
            return [
                run
                for (payload,) in conn.execute("SELECT payload FROM runs")
                if (run := json.loads(payload))["status"]
                not in TERMINAL | {"WAITING_FOR_INPUT"}
            ]

    @staticmethod
    def _existing(conn, scope, key, digest):
        if key is None:
            return None
        row = conn.execute(
            "SELECT body_sha, response FROM idempotency WHERE scope = ? AND key = ?",
            (scope, key),
        ).fetchone()
        if row is None:
            return None
        if row[0] != digest:
            raise RequestError(
                409,
                "IDEMPOTENCY_CONFLICT",
                "Idempotency-Key đã được dùng cho nội dung khác.",
            )
        return json.loads(row[1])

    @staticmethod
    def _remember(conn, scope, key, digest, response):
        if key is not None:
            conn.execute(
                "INSERT INTO idempotency VALUES (?, ?, ?, ?)",
                (scope, key, digest, _encode(response)),
            )

    def certify(self, text, design):
        # Keep only a digest. Clients cannot supply arbitrary frozen requirements.
        stamp = uuid.uuid4().hex
        digest = hashlib.sha256(_encode([text, design]).encode()).hexdigest()
        with self._write(stamp) as conn:
            self._remember(conn, "design", stamp, digest, True)
        return stamp

    def create(self, text, key, reply_language=None, default_topic=None, design=None):
        # The app reconciles generation receipts against the exact task text.
        digest = hashlib.sha256(_encode(text).encode()).hexdigest()
        with self._write("create:" + (key or "")) as conn:
            if (old := self._existing(conn, "create", key, digest)) is not None:
                return old, False
            run_id = uuid.uuid4().hex
            run = {
                "run_id": run_id,
                "run_version": 1,
                "job": 1,
                "status": "RECEIVED",
                "stage": "RECEIVED",
                "text": text,
                "answers": [],
                "messages": [{"role": "user", "text": text}],
            }
            if design is not None:
                stamp = design.get('stamp') if isinstance(design, dict) else None
                payload = {k: v for k, v in design.items() if k != 'stamp'} if stamp else {}
                fingerprint = hashlib.sha256(_encode([text, payload]).encode()).hexdigest()
                if not isinstance(stamp, str) or not self._existing(conn, 'design', stamp, fingerprint):
                    raise RequestError(409, 'INVALID_DESIGN', 'Prepare the design again.')
                run.update(requirements=payload['requirements'], answers=payload['answers'])
                conn.execute("DELETE FROM idempotency WHERE scope='design' AND key=?", (stamp,))
            if default_topic:
                run['default_topic'] = default_topic
            if reply_language:
                run["reply_language"] = reply_language
            conn.execute("INSERT INTO runs VALUES (?, ?)", (run_id, _encode(run)))
            response = submission(run)
            self._remember(conn, "create", key, digest, response)
            return response, True

    def create_receipt(self, key):
        """Read back an accepted command without submitting or executing it again."""
        with self._connect() as conn:
            row = conn.execute('SELECT body_sha,response FROM idempotency WHERE scope=? AND key=?',
                               ('create', key)).fetchone()
        if not row:
            raise RequestError(404, 'COMMAND_NOT_FOUND', 'No accepted generation command was found.')
        return {'action': 'generate', 'status': 'accepted', 'request_sha256': row[0],
                'run_id': json.loads(row[1])['run_id']}

    def answer(self, run_id, body, key):
        scope = f"answer:{run_id}"
        digest = hashlib.sha256(_encode(body).encode()).hexdigest()
        with self._write(run_id) as conn:
            if (old := self._existing(conn, scope, key, digest)) is not None:
                return old, False, 0
            run = self._read(conn, run_id)
            if (
                run["status"] != "WAITING_FOR_INPUT"
                or run["run_version"] != body["expected_run_version"]
                or run["question_set"]["id"] != body["question_set_id"]
            ):
                raise RequestError(
                    409,
                    "STALE_QUESTIONS",
                    "Bộ câu hỏi đã đổi. Tải lại run trước khi gửi.",
                )
            allowed = {question["id"] for question in run["question_set"]["questions"]}
            if not {answer["question_id"] for answer in body["answers"]} <= allowed:
                raise RequestError(
                    400, "INVALID_ANSWER", "Câu trả lời phải thuộc bộ câu hỏi đang chờ."
                )
            if len(run["answers"]) + len(body["answers"]) > MAX_ANSWERS:
                raise RequestError(
                    409,
                    "ANSWER_LIMIT",
                    "Run đã đạt giới hạn số câu trả lời. Tạo run với yêu cầu đầy đủ hơn.",
                )
            reply = "\n".join(answer["value"] for answer in body["answers"])
            run["messages"] = [*conversation(run), {"role": "user", "text": reply}]
            questions = {q['id']: q for q in run['question_set']['questions']}
            for item in body['answers']:
                answer = resolve_answer(questions[item['question_id']], item['value'])
                if answer:
                    run['answers'].append(answer)
            if "reply_language" in body:
                run["reply_language"] = body["reply_language"]
            run["status"] = run["stage"] = "RECEIVED"
            run["run_version"] += 1
            run["job"] += 1
            del run["question_set"]
            self._save(conn, run)
            response = submission(run)
            self._remember(conn, scope, key, digest, response)
            return response, True, run["job"]

    def update(self, run_id, job, data, *, owner=None):
        with self._write(run_id) as conn:
            if owner and not conn.execute('SELECT 1 FROM run_execution WHERE run_id=? AND job=? AND owner=? AND lease_until>?',
                                          (run_id, job, owner, now(conn))).fetchone():
                return False
            run = self._read(conn, run_id)
            if run["job"] != job or run["status"] in TERMINAL | {"WAITING_FOR_INPUT"}:
                return False
            run.update(data)
            run["run_version"] += 1
            self._save(conn, run)
            return True

    def apply_edit(self, run_id, version, requirements, result, note):
        with self._write(run_id) as conn:
            run = self._read(conn, run_id)
            if run["run_version"] != version:
                raise RequestError(409, "STALE_CONVERSATION", "Reload the current version.")
            run["previous_requirements"] = run["requirements"]
            run.update(messages=[*conversation(run), note], requirements=requirements,
                       assumptions=requirements["assumptions"], run_version=version + 1, **result)
            self._save(conn, run)
            return submission(run)

    def saved_chat(self, run_id: str, body: dict, key: str | None):
        digest = hashlib.sha256(_encode(body).encode()).hexdigest()
        with self._connect() as conn:
            return self._existing(conn, f"chat:{run_id}", key, digest)

    def append_chat(
        self, run_id: str, body: dict, key: str | None, turns: list[dict]
    ) -> dict:
        scope = f"chat:{run_id}"
        digest = hashlib.sha256(_encode(body).encode()).hexdigest()
        with self._write(run_id) as conn:
            run = self._read(conn, run_id)
            if self._existing(conn, scope, key, digest) is not None:
                return snapshot(run)
            if run["run_version"] != body["expected_run_version"]:
                raise RequestError(
                    409,
                    "STALE_CONVERSATION",
                    "The conversation changed. Reload and try again.",
                )
            run["messages"] = [*conversation(run), *turns]
            run["run_version"] += 1
            self._save(conn, run)
            self._remember(conn, scope, key, digest, submission(run))
            return snapshot(run)
