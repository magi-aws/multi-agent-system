"""Explicit trial only. Never promote a prompt automatically."""
import sys
import time
import json
from calls import HOLD, OUT, generate
from judge import compare
from evaluate import cached, candidates

TRIAL = 'In each user-facing response explicitly disclose the assumed AWS region.\n'


def run(mode):
    for version, change in [('v1',''),('v2',TRIAL)]:
        for spec in HOLD:
            if mode == 'generate':
                generate(spec,version,change)
            elif mode == 'gates':
                deadline = time.monotonic()+480
                while not (OUT/f"{spec['id']}-{version}-generate.json").exists():
                    if time.monotonic()>deadline or any(json.loads(line)['status']=='quota' for line in (OUT/'calls.jsonl').read_text().splitlines()):
                        raise SystemExit('generation stopped')
                    time.sleep(3)
                for candidate in candidates(spec,version):
                    print(spec['id'],version,cached(candidate)['seconds'],flush=True)
            elif mode == 'compare':
                compare(spec,version,wait=True)
            else:
                raise ValueError(mode)


if __name__ == '__main__':
    run(sys.argv[1])
