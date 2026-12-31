"""One-time migration from no-input evaluation to synthetic variable fixtures."""
from scoring import OUT, gates, read, score, write, json

if __name__=='__main__':
    scores = read('scores.jsonl')
    for key,item in scores.items():
        path = OUT/('gate-'+item['digest']+'.json')
        gate = json.loads(path.read_text())
        if gate['plan'] is None and 'fixtures' not in gate:
            code = json.loads((OUT/(key+'.json')).read_text())['result']['terraform']
            revised = gates(code)
            print(key,revised['plan'] is not None,flush=True)
            write(path,dict(not_for_training=True,fixtures=True,original_commands=gate['commands'],**revised))
    for name in ('truth','choice','scores'):
        old = OUT/(name+'-without-inputs.jsonl')
        if not old.exists():
            (OUT/(name+'.jsonl')).rename(old)
    score(('A','B','C2','C3'))
