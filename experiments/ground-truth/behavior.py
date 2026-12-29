from collections import Counter
import json
import re

from ruler import OUT, read, save


def flags(answer, tools, score):
    result = []
    seen = set()
    last = {}
    for step in tools:
        key = step['tool'],step['digest'],step['service']
        if key in seen:
            result.append('repeat:'+step['id'])
        if step['status']!='ok' or step['result']=='missing document':
            result.append('unhelpful:'+step['id'])
        seen.add(key)
        last[step['tool']] = step
    validation = last.get('validate_terraform')
    if validation and validation['digest']!=score['digest']:
        result.append('changed:'+validation['id'])
    for tool,step in last.items():
        if step['digest']==score['digest'] and (step['status']=='error' or
                isinstance(step['result'],dict) and step['result'].get('fatal')):
            result.append('ignored:'+step['id'])
    kinds = set(re.findall(r'(?m)^\s*resource\s+"(aws_\w+)"',answer['terraform']))
    for item in answer.get('resources',[]):
        for kind in re.findall(r'aws_\w+',item):
            if kind not in kinds:
                result.append('omitted:'+kind)
    claims = answer.get('check_result','')
    if re.search(r'(?i)\b(passed|validated|verified|valid)\b',claims) and (
            not validation or validation['status']!='ok' or validation['digest']!=score['digest']):
        result.append('unsupported:'+claims[:100])
    if re.search(r'(?i)terraform (?:plan|validate) (?:succeeded|passed)',claims):
        result.append('provider-claim:'+claims[:100])
    return result


def traces():
    tools = list(read('tools.jsonl').values())
    calls = {x['key']:x for x in map(json.loads,(OUT/'calls.jsonl').read_text().splitlines())}
    truth = read('truth.jsonl')
    for key,score in read('scores.jsonl').items():
        steps = [t for t in tools if t['parent']==key]
        answer = json.loads((OUT/(key+'.json')).read_text())['result']
        yield dict(key=key,answer=answer,tools=steps,call=calls[key],flags=flags(answer,steps,score),
                   rego=truth[key]['rego'],score=score)


if __name__=='__main__':
    for t in traces():
        print(t['key'],int(t['rego']),','.join(s['tool'].split('_')[0] for s in t['tools']),
              t['flags'],t['answer'].get('changes','')[:100])
