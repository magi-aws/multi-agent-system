"""Read-only Kaggle monitor with durable progress; credentials never enter logs."""
import argparse
from collections import Counter
import json
from pathlib import Path
import time


def case_events(log):
    try:
        blocks = json.loads(log)
    except ValueError:
        blocks = [{"data": log}]
    if not isinstance(blocks, list):
        blocks = [{"data": log}]
    decoder = json.JSONDecoder()
    for block in blocks:
        for line in block.get("data", "").splitlines():
            rest = line.strip()
            while rest.startswith("{"):
                try:
                    value, end = decoder.raw_decode(rest)
                except ValueError:
                    break
                if value.get("event") == "case":
                    yield value
                rest = rest[end:].strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    from kaggle import api
    args.output.mkdir(parents=True, exist_ok=True)
    completed = {}
    while True:
        try:
            status = api.kernels_status(args.kernel)
            name = str(status.status).rsplit('.', 1)[-1]
            log = api.kernels_logs(args.kernel) if name != "QUEUED" else ""
            for row in case_events(log):
                completed[(row['mode'], row['id'])] = row
            snapshot = {"kernel": args.kernel, "status": name, "completed": len(completed),
                "passed": sum(row['passed'] for row in completed.values()),
                "by_task": dict(Counter(row['task'] for row in completed.values())),
                "by_shard": dict(Counter(row.get('shard') for row in completed.values())),
                "failure_message": status.failure_message or None}
            temporary = args.output / 'progress.tmp'
            temporary.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + '\n')
            temporary.replace(args.output / 'progress.json')
            if log:
                (args.output / 'kaggle-log.json').write_text(log)
            print(json.dumps(snapshot, ensure_ascii=False), flush=True)
            if name in {"COMPLETE", "ERROR", "CANCELLED"}:
                return 0 if name == "COMPLETE" else 1
        except Exception as error:
            print(json.dumps({"event": "monitor_read_failed", "type": type(error).__name__}), flush=True)
        time.sleep(30)


if __name__ == "__main__":
    raise SystemExit(main())
