"""Keep persistence and wall-clock measurements outside reward()."""
from lark.exceptions import LarkError
from calls import OUT, PILOT, hashlib, json, save, time
from offline import inspect


def gates(source, log):
    try:
        resources, issues, plan = inspect(source, log)
        return dict(valid=True, checkov=issues, plan=plan)
    except (ValueError, KeyError, TypeError, AttributeError, LarkError, IndexError) as exc:
        return dict(valid=False, error=str(exc)[:180] if type(exc)==ValueError else type(exc).__name__,
                    checkov=[], plan='not planned')


def cached(candidate):
    source = candidate['terraform']
    digest = hashlib.sha256(source.encode()).hexdigest()
    path = OUT/('gate-'+digest+'.json')
    if not path.exists():
        start = time.monotonic()
        commands = []
        result = gates(source, commands)
        save(path, dict(digest=digest, result=result, commands=commands,
                        seconds=round(time.monotonic()-start,3), not_for_training=True))
    return json.loads(path.read_text())


def candidates(spec, version='v1'):
    key = spec['id']
    designs = json.loads((OUT/f'{key}-{version}-generate.json').read_text())['result']['designs']
    path = OUT/f'{key}-engine.json'
    if path.exists():
        engine = json.loads(path.read_text())
        if 'terraform' in engine:
            return [engine, *(designs[1:] if key=='file-01' else designs[:2])]
    return designs


if __name__ == '__main__':
    for spec in PILOT:
        f = OUT/(spec['id']+'-v1-generate.json')
        while not f.exists():
            if any(json.loads(x)['status']=='quota' for x in (OUT/'calls.jsonl').read_text().splitlines()):
                raise SystemExit('quota')
            time.sleep(3)
        for c in candidates(spec):
            item = cached(c)
            print(spec['id'], c['author'], item['result'].get('error',item['result']['plan']),item['seconds'],flush=True)
