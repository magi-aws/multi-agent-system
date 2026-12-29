"""Export allowlisted replay of local observations. Never forward machine or SDK telemetry."""
from pathlib import Path
import json
import logging
import os
import re
import time
import uuid

import requests
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider

from iac_agent import tracing, langsmith_otel
from calls import OUT, record

PROJECT = 'magi-candidate-judge'


def settings():
    # Discard non-allowlisted lines before decoding. No dotenv expansion, shell or subprocess.
    allowed = rb'^\s*(?:export\s+)?(LANGSMITH_(?:API_KEY|ENDPOINT|WORKSPACE_ID))\s*=\s*(.*)$'
    with (Path.home()/'multi-agent-system/.env').open('rb') as stream:
        for line in stream:
            match = re.match(allowed,line)
            if match:
                os.environ[match[1].decode()] = match[2].strip().strip(b'''"'\n''').decode()
    os.environ.update(LANGSMITH_PROJECT=PROJECT,IAC_TRACE_PROVIDER='langsmith',IAC_TRACING='1')
    endpoint,key,_,workspace,*_ = langsmith_otel.settings()
    headers = {'x-api-key':key}
    if workspace:
        headers['X-Tenant-Id']=workspace
    return endpoint,headers


def api(endpoint, headers, path, body=None):
    for attempt in range(3):
        response = requests.request('POST' if body else 'GET',endpoint+path,json=body,headers=headers,
                                    timeout=15,allow_redirects=False)
        if response.status_code != 429 or attempt == 2:
            break
        print('429',flush=True)
        time.sleep(65)
    if not 200<=response.status_code<300:
        raise SystemExit(str(response.status_code))
    return response.json()


def project(endpoint, headers):
    rows = api(endpoint,headers,'/sessions?name='+PROJECT)
    return next((x['id'] for x in rows if x.get('name')==PROJECT),None)


def export(data, client):
    key = data['key']
    with client.start_as_current_observation(name=key,input={'request':data['spec']['request']},
            metadata={'not_for_training':True,'version':data['version']}) as root:
        for step in ('generate','gates','cost','judge','pick'):
            with client.start_as_current_observation(name=step) as stage:
                if step=='generate':
                    for c in data['candidates']:
                        with client.start_as_current_observation(name=c['id']) as generated:
                            source = c['terraform']
                            if re.search(r'/home/|@|(?i:hostname)|AKIA[A-Z0-9]{16}',source):
                                source='[redacted]'
                            generated.update(output={'terraform':source,'not_for_training':True})
                for entry in data['steps']:
                    if entry['parent']!=step:
                        continue
                    with client.start_as_current_observation(name=entry['tool'],as_type='tool',
                            input=entry['args'],metadata={'seconds':entry['seconds'],'retry':entry['retry'],
                                                         'version':entry['version']}) as child:
                        usage=entry.get('tokens') or {}
                        child.update(output={'status':entry['status']},usage_details={
                            'input':usage.get('input_tokens',0),'output':usage.get('output_tokens',0)})
                stage.update(output=data['scores'][step])
        root.update(output=data['scores']['pick'])
        return str(uuid.UUID(int=int(root.id,16)))


def main():
    logging.disable(logging.CRITICAL)
    endpoint,headers=settings()
    remote=project(endpoint,headers)
    print('200',flush=True)
    if not (OUT/'traces.jsonl').exists():
        return
    client = langsmith_otel.LangSmithOtel(endpoint,headers['x-api-key'],PROJECT,
        workspace=headers.get('X-Tenant-Id'),sanitize=tracing.sanitize,
        tracer_provider=TracerProvider(resource=Resource({'service.name':'magi-candidate-judge'})))
    ledger=OUT/'readback.jsonl'
    seen=[json.loads(x) for x in ledger.read_text().splitlines()] if ledger.exists() else []
    try:
        for line in (OUT/'traces.jsonl').read_text().splitlines():
            data=json.loads(line)
            key=data['key']
            if any(x['key']==key and x.get('feedback')==3 for x in seen):
                continue
            trace=next((x["trace"] for x in reversed(seen) if x['key']==key),None)
            if not trace:
                trace=export(data,client)
                client.flush()
                record('readback.jsonl',key=key,trace=trace)
            for _ in range(6):
                time.sleep(2)
                remote=remote or project(endpoint,headers)
                if not remote:
                    continue
                result=api(endpoint,headers,'/runs/query',{'session':[remote],'trace':trace,
                             'limit':100,'select':['id','name','trace_id','parent_run_id']})
                runs=result['runs']
                root=next((r for r in runs if r['name']==key),None)
                if root:
                    children={r['name'] for r in runs if r.get('parent_run_id')==root['id']}
                    if set(data['scores'])<=children:
                        break
            else:
                record('readback.jsonl',key=key,trace=trace,verified=False)
                break
            existing=api(endpoint,headers,'/feedback?run='+root['id'])
            for c in data['candidates']:
                if any(x['key']=='reward-'+c['id'] and x['run_id']==root['id'] for x in existing):
                    continue
                api(endpoint,headers,'/feedback',{'run_id':root['id'],'key':'reward-'+c['id'],
                    'score':round(c['reward']['total'],3),'id':str(uuid.uuid5(uuid.UUID(root['id']),c['id']))})
            record('readback.jsonl',key=key,trace=trace,root=root['id'],verified=True,
                   children=sorted(children),feedback=3)
    finally:
        client.shutdown()


if __name__=='__main__':
    try:
        main()
    except Exception as error:
        raise SystemExit(type(error).__name__) from None
