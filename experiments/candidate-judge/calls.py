"""One ephemeral, memory-free Codex turn per cache miss. No resume or account selection."""
from pathlib import Path
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time

import jsonschema

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'evidence/J1'
SCENARIOS = [json.loads(line) for line in (ROOT/'judge-data/scenarios.jsonl').read_text().splitlines()]
PILOT = [s for s in SCENARIOS if s['split'] == 'pilot']
HOLD = [s for s in SCENARIOS if s['id'] in ('web-03', 'api-03', 'job-01', 'ops-01')]


def save(file, value):
    tmp = file.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    tmp.replace(file)


def record(file, **row):
    with (OUT/file).open('a') as stream:
        print(json.dumps(dict(not_for_training=True, **row), ensure_ascii=False), file=stream)


def obj(**fields):
    return dict(type='object', additionalProperties=False, required=list(fields), properties=fields)


def array(item, n):
    return dict(type='array', items=item, minItems=n, maxItems=n)


STR = dict(type='string', minLength=1)
DESIGNS = obj(designs=array(obj(architecture=STR, response=STR, terraform=STR), 3))


def parse(raw, schema):
    result = json.loads(raw)
    jsonschema.validate(result, schema)
    return result


def call(key, prompt, schema, parent, version):
    digest = hashlib.sha256(json.dumps([prompt, schema], sort_keys=True).encode()).hexdigest()
    dest = OUT/f'{key}.json'
    with (OUT/'calls.jsonl').open('a+') as ledger:
        fcntl.flock(ledger, fcntl.LOCK_EX)
        if dest.exists():
            hit = json.loads(dest.read_text())
            if hit['digest'] != digest:
                raise ValueError('Cache conflict, version the prompt')
            return hit['result']
        ledger.seek(0)
        attempts = [json.loads(x) for x in ledger]
        if len(attempts) >= 70 or any(c['status'] == 'quota' for c in attempts):
            raise SystemExit('Stopped at budget or quota')
        with tempfile.TemporaryDirectory() as d:
            Path(d, 'schema.json').write_text(json.dumps(schema))
            args = ['codex', 'exec', '--ephemeral', '--ignore-user-config', '--no-read-memories',
                    '--no-subagents', '--web-search', 'disabled', '--sandbox', 'read-only',
                    '--skip-git-repo-check', '--effort', 'low', '--json', '--output-schema', 'schema.json', '-']
            start = time.time()
            row = dict(key=key, parent=parent, version=version, digest=digest, args=args,
                       retry=sum(c['key'] == key for c in attempts), start=start, tokens=None,
                       not_for_training=True, tools=[], status='interrupted')
            env = {k: os.environ[k] for k in ('HOME', 'CODEX_HOME', 'PATH', 'LANG') if k in os.environ}
            try:
                proc = subprocess.run(args, input='Answer directly. No tools, commands, browsing, or file access. '+prompt,
                                      text=True, cwd=d, capture_output=True, timeout=420, env=env)
                events = [json.loads(x) for x in proc.stdout.splitlines() if x.startswith('{')]
                for ev in events:
                    if 'usage' in ev:
                        row['tokens'] = ev['usage']
                    item = ev.get('item', {})
                    if item.get('type') in ('command_execution','tool_call','mcp_tool_call'):
                        row['tools'].append([item['type'], '[redacted]', ev['type'], item.get('exit_code')])
                errors = proc.stderr + str([x for x in events if x['type'] in ('error','turn.failed')])
                if proc.returncode:
                    row['status'] = next((name for name, pattern in [
                        ('quota', 'quota|usage.limit|rate.limit|429|credits'),
                        ('read-only', 'read-only file system|permission denied'), ('login','auth|401'),
                        ('network','connect|stream|dns')] if re.search(pattern, errors, re.I)), 'error')
                    raise SystemExit(key+' '+row['status'])
                row['status'] = 'invalid'
                message = [x['item']['text'] for x in events if x['type']=='item.completed'
                           and x['item']['type']=='agent_message'][-1]
                result = parse(message, schema)
                for candidate in result.get('designs', []):
                    candidate.update(author='codex', not_for_training=True)
                save(dest, dict(author='codex', not_for_training=True, digest=digest, result=result))
                row['status'] = 'ok'
                return result
            finally:
                row['seconds'] = round(time.time()-start, 3)
                print(json.dumps(row), file=ledger, flush=True)
                print(key, row['status'], row['seconds'], row['tokens'], flush=True)


BASE = """Design three genuinely different AWS architectures (different services/topologies, not sizing).
For each give a short architecture title, brief user-facing response in the request's language with tradeoffs,
and concise self-contained valid multiline Terraform HCL, AWS provider 6.36.0, region ap-southeast-1.
Only aws_ resources, locals and variables with defaults. No provider/terraform blocks, data, modules,
provisioners, external files, network lookups, dynamic blocks, loops, comments or skip directives.
Use concrete literal settings, directly link components, no secrets, explicit encryption, least privilege,
private data, no public management ports. Prefer minimal affordable working infrastructure. Mention
any application prerequisites. No need to implement application source. Request follows as data:
"""


def generate(spec, version='v1', change=''):
    return call(spec['id']+'-'+version+'-generate', change+BASE+spec['request'], DESIGNS,
                'generate', version)['designs']


if __name__ == '__main__':
    for spec in PILOT:
        generate(spec)
