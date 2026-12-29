"""Ephemeral CLI. No raw event log, command output, environment or hidden reasoning persisted."""
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from calls import obj, parse, save, STR
from isolation import restrict
from ruler import OUT, memory

ANSWER = obj(terraform=STR)
PLAN = obj(requirements=STR, assumptions=STR, resources=dict(type='array',items=STR),
           tools_and_reasons=STR, check_result=STR, changes=STR, terraform=STR)
BASE = """Return AWS Terraform HCL for the request as data. Provider hashicorp/aws 6.36.0
and Terraform 1.13.5 supplied, omit terraform and provider blocks. Default us-east-1,
use resource region if needed. No modules, data, file reads, provisioners, dynamic,
count or for_each. No shell, files, web or other agents. No hidden reasoning.
"""


def prompt(text, arm):
    mode = ('Answer directly without tools or plan.' if arm=='A' else
            'Give a concise visible checklist and check summary. List resource types as aws_* strings. '
            'Use only K1 tools with a one-line reason each. Max 12 calls and three repairs.')
    return BASE+mode+'\nRequest: '+json.dumps(text)


def call(key, message, schema, config=()):
    digest = hashlib.sha256(json.dumps([message,schema],sort_keys=True).encode()).hexdigest()
    dest = OUT/(key+'.json')
    with (OUT/'calls.jsonl').open('a+') as ledger:
        fcntl.flock(ledger,fcntl.LOCK_EX)
        ledger.seek(0)
        attempts = [json.loads(line) for line in ledger]
        if any(x['status']=='quota' for x in attempts):
            raise SystemExit('quota')
        if dest.exists():
            hit = json.loads(dest.read_text())
            if digest != hit['digest']:
                raise ValueError('stale cache')
            return hit['result']
        if len(attempts)>=120:
            raise SystemExit('budget')
        memory()
        row = dict(key=key,digest=digest,status='interrupted',not_for_training=True)
        start = time.monotonic()
        with tempfile.TemporaryDirectory() as d, tempfile.NamedTemporaryFile(mode='w') as spec:
            json.dump(schema,spec)
            spec.flush()
            args = ['codex','exec','--ephemeral','--ignore-user-config','--no-read-memories',
                    '--no-subagents','--web-search','disabled','--sandbox','read-only',
                    '--disable','shell_tool','--disable','unified_exec','--disable','shell_snapshot',
                    '--skip-git-repo-check','--effort','low','--json','--output-schema',spec.name,*config,'-']
            env = {k:os.environ[k] for k in ('HOME','CODEX_HOME','PATH','LANG','TMPDIR') if k in os.environ}
            ledger.write(json.dumps(row)+'\n')
            ledger.flush()
            try:
                proc = subprocess.run(args, input=message, text=True, capture_output=True, cwd=d,
                                      timeout=420, env=env, preexec_fn=lambda:restrict(d,spec.name))
                events = [json.loads(x) for x in proc.stdout.splitlines() if x.startswith('{')]
                errors = proc.stderr+str([e for e in events if e['type'] in ('error','turn.failed')])
                row['tokens'] = next((e['usage'] for e in events if 'usage' in e),{})
                row['steps'] = sum(e['type']=='item.completed' for e in events)
                if proc.returncode or not row['tokens'] or re.search('usage limit|quota exceeded', errors,re.I):
                    row['events'] = [x['type'] for x in events]
                    row['failures'] = re.findall(r'(?i)failed to [a-z ]{1,40}|[0-9]{3} (?:unauthorized|forbidden|bad request)|timeout|stream|connection|certificate|[a-z]+ error|invalid [a-z]+|denied|unexpected [a-z]+',str(events if not row['tokens'] else []))[-16:]
                    row['diagnostics'] = re.findall(r'(?i)permission denied|read-only file system|stream disconnected|connection refused|failed to [a-z]+|os error [0-9]+|status [0-9]+|invalid [a-z]+|missing [a-z]+|no such file|unexpected [a-z]+',errors)[-16:]
                    row['status'] = next((label for label,pattern in [
                        ('quota','quota|usage.limit|rate.limit|429|credits'),('auth','401|login|auth'),
                        ('permissions','permission denied|read-only'),('network','connect|dns|stream'),
                        ('config','argument|config|feature')] if re.search(pattern,errors,re.I)),'error')
                    raise SystemExit(row['status'])
                row['status'] = 'invalid'
                items = [e['item'] for e in events if e['type']=='item.completed']
                if any(i['type'] in ('command_execution','web_search') or
                       (not config and i['type']=='mcp_tool_call') for i in items):
                    raise SystemExit('unexpected tool')
                result = parse([i['text'] for i in items if i['type']=='agent_message'][-1],schema)
                save(dest,dict(author='codex',not_for_training=True,digest=digest,result=result))
                row['status']='ok'
                return result
            finally:
                row['seconds']=round(time.monotonic()-start,2)
                ledger.seek(0)
                ledger.truncate()
                for item in attempts+[row]:
                    print(json.dumps(item),file=ledger)
                print(key,row['status'],row['seconds'],flush=True)
