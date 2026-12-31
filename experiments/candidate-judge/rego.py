"""Reference-only sanity check. No prompt or model involved."""
import csv
import json
from calls import OUT
from pathlib import Path
from calls import record
from offline import inspect

if __name__ == '__main__':
    done = OUT/"rego.jsonl"
    prior = [json.loads(line) for line in done.read_text().splitlines()] if done.exists() else []
    with (Path.home()/'magi-data/raw/iac-eval-v2/data.csv').open() as f:
        for row in csv.DictReader(f):
            if row['task_id'][-3:] not in '163 134 171 177 234 265 266 268 269 199'.split():
                continue
            if any(x["task"]==row["task_id"] and x["result"] is True for x in prior):
                continue
            source = row['reference_output']
            # Substitute only the benchmark's version header with the local pins.
            if not source.startswith('terraform {'):
                raise ValueError('unexpected header')
            code = source.split('\n}',1)[1]
            log = []
            try:
                status = inspect(code,log,row['rego_policy'])
            except ValueError as exc:
                status = str(exc)
            print(row['task_id'],status,flush=True)
            record('rego.jsonl', retry=sum(x['task']==row['task_id'] for x in prior), task=row['task_id'], result=status, commands=log)
