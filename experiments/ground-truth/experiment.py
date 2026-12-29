import json
from agent import ANSWER, call, prompt
from baseline import split
from checklist import checklist
from ruler import OUT, request, usable, read


def freeze():
    tasks = usable()
    assert set(read('engine.jsonl'))==set(tasks)
    cases = {}
    for group, keys in split(tasks).items():
        for key in keys:
            text = request(tasks[key]['prompt'])
            cases[key[-3:]] = dict(group=group, text=text, facts=checklist(text),not_for_training=True)
    path = OUT/'cases.json'
    if path.exists():
        assert json.loads(path.read_text())==cases
    else:
        path.write_text(json.dumps(cases,indent=2))
    return cases


if __name__=='__main__':
    for key, case in freeze().items():
        call('A-'+key,prompt(case['text'],'A'),ANSWER)
    from agent import PLAN
    from tools_k1 import gateway

    for arm in ('B','C2','C3'):
        for key, case in freeze().items():
            label = arm+'-'+key
            with gateway(label) as config:
                call(label,prompt(case['text'],arm),PLAN,config)
                if not any(t['parent']==label for t in read('tools.jsonl').values()):
                    raise SystemExit('No MCP calls: '+label)
