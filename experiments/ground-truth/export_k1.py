"""Replay only synthetic requests, generated HCL and numeric evaluations."""
import json
import re
import calls
import publish
from ruler import OUT, read


def replay():
    scores, truth, choices, reviews = [read(x+'.jsonl') for x in ('scores','truth','choice','reviews')]
    for key, case in json.loads((OUT/'cases.json').read_text()).items():
        candidates = []
        stages = {s:{} for s in ('generate','gates','cost','judge','pick')}
        for arm in ('A','B','C2','C3','D'):
            label = arm+'-'+key
            if label not in scores:
                continue
            score = scores[label]
            parts = score['parts']
            code = json.loads((OUT/(label+'.json')).read_text())['result']['terraform']
            if re.search(r'(?i)username|user_name|hostname|/home/|@|AKIA[A-Z0-9]{16}|password',code):
                code = '[redacted]'
            candidates.append(dict(id=arm,terraform=code,reward=dict(total=score['total'])))
            stages['generate'][arm] = True
            stages['gates'][arm] = dict(rego=truth[label]['rego'],valid=parts['valid'],
                                        fatal=len(parts['fatal']),findings=len(parts['checkov']))
            stages['cost'][arm] = parts['cost']['total']
            if arm!='D':
                stages['judge'][arm] = [reviews[key+'-'+d]['reviews'][arm]['fits'] for d in '01']
        stages['pick'] = dict(top=choices[key]['top'])
        yield dict(key='k1-'+key,version='K1',not_for_training=True,spec=dict(request=case['text']),
                   candidates=candidates,steps=[],scores=stages)


if __name__=='__main__':
    publish.PROJECT = 'magi-ground-truth'
    publish.OUT = calls.OUT = OUT
    with (OUT/'traces.jsonl').open('w') as stream:
        for item in replay():
            print(json.dumps(item),file=stream)
    try:
        publish.main()
    except Exception as error:
        raise SystemExit(type(error).__name__) from None
