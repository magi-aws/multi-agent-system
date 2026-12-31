import csv
import json
from pathlib import Path
import re
import time
from unittest.mock import patch

import offline

OUT = Path(__file__).resolve().parents[3]/'evidence/K1'
DATA = Path.home()/'magi-data/raw/iac-eval-v2/data.csv'


def rows():
    with DATA.open() as stream:
        return {r['task_id']: r for r in csv.DictReader(stream)}


def request(prompt):
    head, sep, _ = prompt.partition('## Intent')
    if not sep or not re.fullmatch(r'# Task \d+\s*', head.splitlines()[0]):
        raise ValueError('unexpected prompt')
    return head.split('\n', 1)[1].strip()


def memory():
    while int(re.search(r"MemAvailable: +([0-9]+)", Path("/proc/meminfo").read_text())[1]) < 900*1024:
        time.sleep(3)


def preflight(source):
    try:
        return original(source)
    except ValueError as exc:
        if str(exc) != 'no substantive infrastructure':
            raise
    # Name-only services are legitimate here. The dummy block is parsed only.
    resources = original(source + '\nresource "aws_vpc" "k1_probe" { enable_dns_support = true }')
    del resources['aws_vpc.k1_probe']
    if not 1 <= len(resources) <= 100:
        raise ValueError('empty or excessive resources')
    return resources


original = offline.preflight


def evaluate(code, policy, mutate=False):
    run = offline.run
    result = dict(commands=[], reason='policy failed')

    def observe(folder, log, *args, stdin=None):
        memory()
        proc = run(folder, log, *args, stdin=stdin)
        if proc.returncode:
            result['reason'] = ' '.join(args[:2])+' failed'
            if args[1]=='plan':
                result['reason'] += ' '+','.join(re.findall('Error: (.*)',proc.stderr)[:2])
        if args[0]=='opa' and mutate and not proc.returncode:
            plan = json.loads(stdin)
            for label, count in [('empty',0),('drop_one',-1)]:
                broken = json.loads(stdin)
                resources = plan['planned_values']['root_module']['resources']
                removed = {r['address'] for r in resources[count:]}
                broken['planned_values']['root_module']['resources'] = resources[:count]
                broken['resource_changes'] = [r for r in plan['resource_changes'] if r['address'] not in removed]
                check = run(folder, log, *args, stdin=json.dumps(broken))
                result[label] = check.stdout.strip()=='true' if not check.returncode else None
        return proc

    try:
        with patch.object(offline,'run',observe), patch.object(offline,'preflight',preflight):
            passed = offline.inspect(code,result['commands'],policy)
        if passed:
            result['reason'] = 'pass'
    except Exception as exc:
        result['reason'] = str(exc)[:160] if isinstance(exc,ValueError) else type(exc).__name__
    return result


def read(name):
    path = OUT/name
    return {r['id']:r for r in map(json.loads,path.read_text().splitlines())} if path.exists() else {}


def save(name, key, **data):
    with (OUT/name).open('a') as stream:
        print(json.dumps(dict(id=key,not_for_training=True,**data)),file=stream)


def reference(row):
    code = row['reference_output'].split('\n}', 1)[1]
    code = re.sub(r"^\s*#.*", "", code)
    match = re.match(r'^\s*provider "aws"\s*{([^{}]*)}', code)
    region = 'us-east-1'
    if match:
        body = re.sub(r'#.*', '', match[1])
        literal = re.fullmatch(r'\s*region\s*=\s*"([a-z0-9-]+)"\s*', body)
        if literal:
            region = literal[1]
            code = code[match.end():]
    return code, region


def usable():
    refs = read('refs.jsonl')
    assert len(refs) == 186
    return {k:r for k,r in rows().items()
            if refs[k]['reason']=='pass' and refs[k].get('empty') is False}


if __name__=='__main__':
    done = read('refs.jsonl')
    for key,row in rows().items():
        code, region = reference(row)
        prior = done.get(key)
        if prior and prior['reason'] != 'KeyError' and (prior.get('region') or (
                prior['reason'] not in ('no substantive infrastructure','KeyError','terraform plan failed ')
                and (region=='us-east-1' or not prior['commands']))):
            continue
        with patch.object(offline,'PROVIDER',offline.PROVIDER.replace('ap-southeast-1',region)):
            result = evaluate(code,row['rego_policy'],True)
        if result['reason']=='KeyError':
            result['reason']='unsupported provider alias'
        if 'data/module' in result['reason']:
            result['reason'] += ' '+','.join(sorted(set(re.findall('data "([^"]+)"', code))))
        save('refs.jsonl',key,region=region,**result)
        print(key,result['reason'],flush=True)
