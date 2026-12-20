"""Resume one checkpoint only after Codex explicitly permits ordinary usage.

The waiting phase calls account metadata RPCs, never model turns, login/logout,
earned resets, or workspace notifications. Only filtered usage is persisted.
An exhausted or unknown account remains waiting. A failed resume is not retried.
"""

import argparse
import hashlib
import json
import os
import queue
import signal
import subprocess
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path


def now():
    return datetime.now(UTC).isoformat()


def pick(value, keys):
    if not isinstance(value, dict):
        return None
    return {key: value[key] for key in keys if key in value}


def filtered_bucket(value):
    value = value if isinstance(value, dict) else {}
    result = pick(value, ["limitId", "planType", "rateLimitReachedType", "spendControlReached"])
    for field in ["primary", "secondary"]:
        result[field] = pick(value.get(field), ["usedPercent", "windowDurationMins", "resetsAt"])
    result["credits"] = pick(value.get("credits"), ["hasCredits", "unlimited", "balance"])
    result["individualLimit"] = pick(value.get("individualLimit"),
        ["limit", "remainingPercent", "resetsAt", "unit", "used"])
    return result


def filtered_limits(result):
    return {
        "ordinaryUsageAllowed": result.get("ordinaryUsageAllowed"),
        "rateLimits": filtered_bucket(result.get("rateLimits")),
        "rateLimitsByLimitId": {key: filtered_bucket(value) for key, value in
            (result.get("rateLimitsByLimitId") or {}).items()},
        "available_reset_count": (result.get("rateLimitResetCredits") or {}).get("availableCount"),
    }


def usage_allowed(snapshot):
    """Null/missing/ambiguous permission never means recovery."""
    if snapshot.get("probe_errors") or snapshot.get("timed_out_request_ids"):
        return False
    if snapshot.get("ordinaryUsageAllowed") is not True:
        return False
    account = snapshot.get("account") or {}
    if account.get("type") != "chatgpt":
        return False
    buckets = [snapshot.get("rateLimits") or {}]
    codex = (snapshot.get("rateLimitsByLimitId") or {}).get("codex")
    if codex:
        buckets.append(codex)
    for bucket in buckets:
        if bucket.get("rateLimitReachedType") or bucket.get("spendControlReached") is True:
            return False
        for name in ["primary", "secondary"]:
            if (bucket.get(name) or {}).get("usedPercent", 0) >= 100:
                return False
        individual = bucket.get("individualLimit") or {}
        if individual.get("limit") != "unlimited" and individual.get("remainingPercent", 100) <= 0:
            return False
    return True


def probe(cli, repo, timeout=45):
    """RPC responses may contain identities. Persist only explicit safe fields."""
    snapshot = {"checked_at": now(), "model_calls": 0, "login_mutations_requested": False}
    process = subprocess.Popen([str(cli), "app-server", "--stdio"], cwd=repo,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, start_new_session=True)
    messages = queue.Queue()

    def read_messages():
        for line in process.stdout:
            try:
                messages.put(json.loads(line))
            except json.JSONDecodeError:
                pass

    reader = threading.Thread(target=read_messages, daemon=True)
    reader.start()

    def send(value):
        process.stdin.write(json.dumps(value) + "\n")
        process.stdin.flush()

    try:
        send({"id": 0, "method": "initialize", "params": {"clientInfo": {
            "name": "magi_usage_guard", "title": "MAGI usage guard", "version": "1.0.0"}}})
        pending = {0}
        deadline = time.monotonic() + timeout
        while pending and time.monotonic() < deadline:
            try:
                message = messages.get(timeout=1)
            except queue.Empty:
                if process.poll() is not None:
                    break
                continue
            request_id = message.get("id")
            if request_id not in pending:
                continue
            pending.remove(request_id)
            if "error" in message:
                snapshot.setdefault("probe_errors", []).append({
                    "request_id": request_id, "code": message["error"].get("code")})
            elif request_id == 0:
                send({"method": "initialized", "params": {}})
                send({"id": 1, "method": "account/read", "params": {"refreshToken": False}})
                send({"id": 2, "method": "account/rateLimits/read"})
                pending.update({1, 2})
            elif request_id == 1:
                snapshot["account"] = pick(message["result"].get("account"), ["type", "planType"])
            elif request_id == 2:
                snapshot.update(filtered_limits(message["result"]))
        if pending:
            snapshot["timed_out_request_ids"] = sorted(pending)
    except (OSError, ValueError, KeyError, TypeError):
        snapshot["probe_errors"] = [{"kind": "PROTOCOL_OR_PROCESS_FAILURE"}]
    finally:
        try:
            process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        reader.join(timeout=1)
        process.stdout.close()
    snapshot["resume_allowed"] = usage_allowed(snapshot)
    return snapshot


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


def resume_command(args):
    # --subagents is inherited from the saved thread. CLI rejects it on resume.
    return ["timeout", "--kill-after=30s", f"{args.run_seconds}s", str(args.cli),
        "exec", "--approve-for-me", "-c", 'model_reasoning_effort="high"',
        "--color", "never", "--json", "-C", str(args.repo),
        "--add-dir", str(args.artifacts), "-o", str(args.job / "agent-last-message.md"),
        "resume", args.thread, "-"]


def run(args):
    if os.geteuid() != 1000 or Path.home() != Path("/home/ubuntu"):
        raise ValueError("Expected the authorized ubuntu VM user and its actual home")
    for name in ["cli", "repo", "artifacts", "job", "task"]:
        setattr(args, name, getattr(args, name).resolve())
    if not args.job.is_relative_to(args.artifacts) or args.job == args.artifacts:
        raise ValueError("Job must be inside the VM artifact directory")
    if not (args.repo / ".git").exists():
        raise ValueError("Expected a Git checkout/worktree")
    uuid.UUID(args.thread)
    if not 60 <= args.poll_seconds <= 1800 or not 60 <= args.wait_seconds <= 86400:
        raise ValueError("Polling must be bounded; minimum interval is one minute")
    if not 60 <= args.run_seconds <= 7200:
        raise ValueError("Worker run must be bounded to at most two hours")
    task_bytes = args.task.read_bytes()
    args.job.mkdir(parents=True, exist_ok=False)
    (args.job / "task.md").write_bytes(task_bytes)
    receipt = {
        "started": now(), "thread_id": args.thread, "repository": str(args.repo),
        "task_sha256": hashlib.sha256(task_bytes).hexdigest(),
        "guard_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "wait_cap_seconds": args.wait_seconds, "poll_seconds": args.poll_seconds,
        "run_cap_seconds": args.run_seconds, "maximum_resume_attempts": 1,
        "reasoning_effort": "high", "subagents": "inherited from checkpoint",
        "training_ready": False,
    }
    deadline = time.monotonic() + args.wait_seconds
    while True:
        try:
            snapshot = probe(args.cli, args.repo)
        except OSError:
            snapshot = {"checked_at": now(), "resume_allowed": False,
                "probe_errors": [{"kind": "PROCESS_UNAVAILABLE"}], "model_calls": 0}
        with (args.job / "usage-history.jsonl").open("a") as history:
            history.write(json.dumps(snapshot, ensure_ascii=False) + "\n")
        receipt.update(status="WAITING_USAGE", last_usage=snapshot)
        write_json(args.job / "status.json", receipt)
        if snapshot["resume_allowed"]:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            receipt.update(status="WAIT_EXPIRED_NO_MODEL_CALL", finished=now())
            write_json(args.job / "status.json", receipt)
            return
        time.sleep(min(args.poll_seconds, remaining))
    command = resume_command(args)
    env = {**os.environ, "PATH": str(args.cli.parent) + ":" + os.environ.get("PATH", "")}
    with (args.job / "task.md").open("rb") as prompt, \
            (args.job / "codex-events.jsonl").open("wb") as log, \
            (args.job / "codex-stderr.log").open("wb") as errors:
        process = subprocess.Popen(command, cwd=args.repo, env=env,
            stdin=prompt, stdout=log, stderr=errors)
        receipt.update(status="WORKER_RUNNING", model_resume_attempts=1,
                       worker_started=now(), process_pid=process.pid)
        write_json(args.job / "status.json", receipt)
        result = process.wait()
    receipt.update(status="WORKER_EXITED", exit_code=result, finished=now(),
                   dataset_completion_proven=False)
    write_json(args.job / "status.json", receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, default=Path("/home/ubuntu/.local/bin/codex"))
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, default=Path("/home/ubuntu/magi-dataset-artifacts"))
    parser.add_argument("--job", type=Path, required=True)
    parser.add_argument("--task", type=Path, required=True)
    parser.add_argument("--thread", required=True)
    parser.add_argument("--poll-seconds", type=int, default=300)
    parser.add_argument("--wait-seconds", type=int, default=21600)
    parser.add_argument("--run-seconds", type=int, default=5400)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
