"""Persist blind scores and selections before opening any policy."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

import offline
from calls import save as write
from checklist import check, pick
from cost import estimate
from reward import security
from ruler import OUT, memory, preflight, read, rows, save
from tools_k1 import RATES


def inputs(code):
    doc = offline.hcl2.loads(code,serialization_options=offline.PARSE_OPTIONS)
    placeholders = {'instance_class':'db.t4g.micro','vpc_id':'vpc-0123456789abcdef0'}
    result = {}
    for block in doc.get('variable',[]):
        for key,body in block.items():
            if 'default' in body:
                continue
            value = placeholders.get(key,'offline-'+key.replace('_','-'))
            if 'password' in key:
                value = 'OfflineOnly1234'
            if key.endswith('_arn'):
                value = ('arn:aws:iam::123456789012:role/offline' if 'role' in key else
                         'arn:aws:lambda:us-east-1:123456789012:function:offline')
            result[key] = value
    return result


def gates(code):
    run = offline.run
    log = []
    plan = None

    def observed(folder, commands, *args, **kwargs):
        nonlocal plan
        memory()
        if args[:2]==('terraform','plan') and inputs(code):
            (folder/'offline.auto.tfvars.json').write_text(json.dumps(inputs(code)))
        result = run(folder,commands,*args,**kwargs)
        if args[:2]==('terraform','plan') and not result.returncode:
            memory()
            shown = run(folder,commands,'terraform','show','-json','plan')
            if not shown.returncode:
                plan = json.loads(shown.stdout)
        return result

    provider = offline.PROVIDER.replace('ap-southeast-1','us-east-1')
    start = time.monotonic()
    try:
        with patch.object(offline,'run',observed), patch.object(offline,'preflight',preflight), patch.object(offline,'PROVIDER',provider):
            _, issues, _ = offline.inspect(code,log)
        result = dict(valid=True,checkov=issues)
    except Exception as exc:
        result = dict(valid=False,error=str(exc)[:150] if type(exc)==ValueError else type(exc).__name__,checkov=[])
    return dict(**result,plan=plan,commands=log,seconds=round(time.monotonic()-start,3))


def reward(facts,code,gate):
    parts = {k:v for k,v in gate.items() if k!='plan'}
    if not gate['valid'] and gate.get('error')!='Checkov no coverage':
        return dict(total=0,parts=parts,reasons=[gate['error']])
    resources = preflight(code)
    fatal = security(resources,code)
    cost = estimate(dict(region='us-east-1',prices=RATES),resources)
    met = check(facts,resources,'us-east-1')
    hits = sum(v is True for v in met.values())
    parts.update(fatal=fatal,cost=cost,met=met,hits=hits)
    n = len(gate['checkov'])
    price = 1/(1+cost['total']) if cost['complete'] and all(met.values()) else 0
    quality = 1/(n+2)+price/((n+1)*(n+2))
    total = .05 if fatal else .1+.9*(hits+quality)/(len(met)+1)
    if not gate['valid']:
        return dict(total=0,parts=parts,reasons=[gate['error']]+fatal)
    return dict(total=total,parts=parts,reasons=fatal+[k for k,v in met.items() if not v])


def truth(plan,policy):
    if plan is None:
        return None
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder)/'policy.rego').write_text(policy)
        result = offline.run(folder,[],'opa','eval','--format=raw','--stdin-input','-d','policy.rego',
                             'data.terraform.policy.main',stdin=json.dumps(plan))
        return result.stdout.strip()=='true' if not result.returncode else None


def score(arms):
    cases = json.loads((OUT/'cases.json').read_text())
    scored = read('scores.jsonl')
    for key, case in cases.items():
        group = {}
        for arm in arms:
            label = arm+'-'+key
            if arm == "D" and not (OUT/(label+".json")).exists():
                continue
            if label not in scored:
                code = json.loads((OUT/(label+'.json')).read_text())['result']['terraform']
                digest = hashlib.sha256(code.encode()).hexdigest()
                path = OUT/('gate-'+digest+'.json')
                if not path.exists():
                    write(path,dict(not_for_training=True,**gates(code)))
                gate = json.loads(path.read_text())
                value = reward(case['facts'],code,gate)
                save('scores.jsonl',label,author='codex',digest=digest,**value)
                scored[label] = value
                print(label,gate['valid'],gate['seconds'],flush=True)
            if arm in ('B','C2','C3'):
                group[arm] = scored[label]['parts']
        if group and key not in read('choice.jsonl'):
            save('choice.jsonl',key,top=pick(group))
    data = rows()
    done = read('truth.jsonl')
    for label,value in read('scores.jsonl').items():
        if label in done:
            continue
        gate = json.loads((OUT/('gate-'+value['digest']+'.json')).read_text())
        passed = truth(gate['plan'],data['aws/task-'+label.split('-')[1]]['rego_policy'])
        save('truth.jsonl',label,rego=passed)


if __name__=='__main__':
    score(('A','B','C2','C3'))
