"""Capture Kaggle's live SSE log and print compact progress summaries."""
import argparse
from collections import Counter
import json
from pathlib import Path
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--langsmith-env', type=Path)
    args = parser.parse_args()
    from kaggle import api
    args.output.mkdir(parents=True, exist_ok=True)
    relay = None
    if args.langsmith_env:
        from trace_io import LangSmithCloud, LiveRelay
        relay = LiveRelay(LangSmithCloud(args.langsmith_env), args.output / 'langsmith.uploads.jsonl')
    from watch import case_events
    completed = {}
    existing = args.output / 'events.jsonl'
    if existing.is_file():
        events = [json.loads(line) for line in existing.read_text().splitlines()]
        completed = {(row['mode'], row['id']): row for row in case_events(json.dumps(events))}
    with (args.output / 'events.jsonl').open('a', encoding='utf-8') as stream:
        while True:
            pending = ''
            try:
                for event in api.kernels_logs_stream(args.kernel):
                    stream.write(json.dumps(event, ensure_ascii=False) + '\n')
                    stream.flush()
                    pending += event.get('data', '')
                    while '\n' in pending:
                        line, pending = pending.split('\n', 1)
                        try:
                            row = json.loads(line)
                        except ValueError:
                            continue
                        if not isinstance(row, dict):
                            continue
                        if relay and row.get('event') == 'otel_chunk':
                            if relay.feed(row):
                                state = {'event': 'live_trace_uploaded', 'spans': relay.spans, 'batches': len(relay.acknowledged)}
                                (args.output / 'live-tracing.json').write_text(json.dumps(state, indent=2) + '\n')
                                if len(relay.acknowledged) % 10 == 0:
                                    print(json.dumps(state), flush=True)
                        elif row.get('event') == 'case':
                            key = (row['mode'], row['id'])
                            if key in completed:
                                continue
                            completed[key] = row
                            snapshot = {'completed': len(completed), 'passed': sum(item['passed'] for item in completed.values()),
                                'by_task': dict(Counter(item['task'] for item in completed.values())),
                                'by_shard': dict(Counter(item.get('shard') for item in completed.values())),
                                'last_case': row}
                            temporary = args.output / 'progress.tmp'
                            temporary.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + '\n')
                            temporary.replace(args.output / 'progress.json')
                            if len(completed) % 20 == 0:
                                print(json.dumps(snapshot, ensure_ascii=False), flush=True)
                        elif row.get('event') in {'all_shards_finished', 'output_archive'}:
                            print(json.dumps(row, ensure_ascii=False), flush=True)
            except Exception as error:
                print(json.dumps({'event': 'stream_reconnect', 'type': type(error).__name__}), flush=True)
            status = str(api.kernels_status(args.kernel).status).rsplit('.', 1)[-1]
            if status in {'COMPLETE', 'ERROR', 'CANCELLED'}:
                return
            time.sleep(5)


if __name__ == '__main__':
    main()
