"""Judge as soon as all three candidates have offline results. Serialize model calls."""
from calls import OUT, PILOT, hashlib, time, json
from evaluate import candidates
from judge import compare


def main():
    pending = list(PILOT)
    deadline = time.monotonic()+1800
    while pending and time.monotonic()<deadline:
        if any(json.loads(x)['status']=='quota' for x in (OUT/'calls.jsonl').read_text().splitlines()):
            raise SystemExit('quota')
        for spec in pending:
            if not (OUT/(spec['id']+'-v1-generate.json')).exists():
                continue
            if all((OUT/('gate-'+hashlib.sha256(c['terraform'].encode()).hexdigest()+'.json')).exists()
                   for c in candidates(spec)):
                compare(spec,wait=True)
                pending.remove(spec)
                break
        else:
            time.sleep(3)


if __name__=='__main__':
    main()
