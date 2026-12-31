"""Loopback MCP gateway. Only fixed service terms leave the machine."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import hashlib
import json
import re
import secrets
import threading
import time

import requests

from calls import obj, STR
from cost import estimate
from reward import security
from ruler import preflight, save

SERVICES = """db_instance dynamodb_contributor_insights redshift_cluster lightsail_instance
lightsail_database dax_parameter_group s3_bucket_public_access_block s3_bucket eks_addon
elasticache_user iam_group lambda_layer_version kinesis_video_stream s3_bucket_ownership_controls
egress_only_internet_gateway lightsail_distribution lightsail_bucket dax_cluster lex_bot
lex_intent iam_role vpc dynamodb_table sns_topic instance subnet security_group""".split()
TOOLS = {
    'terraform_docs':'Read provider resource arguments for one generic service slug.',
    'aws_knowledge':'Search public AWS Knowledge docs for a generic service.',
    'validate_terraform':'Check HCL syntax and J1 restrictions only. Provider validation follows offline.',
    'check_security':'Scan HCL for fatal security issues. Checkov runs later.',
    'estimate_cost':'Estimate monthly USD for supported resources. Incomplete is unknown.',
}
RATES = {'us-east-1':{'S3':.023,'S3-API-Tier1':.000005,'S3-API-Tier2':.0000004,
                      'RDS-gp3':.115,'db.t3.micro':.017,'db.t4g.micro':.016,'db.t4g.large':.129,
                      't3.micro':.0104,'gp3':.08,'IPv4':.005}}


def docs(name, slug):
    if slug not in SERVICES:
        raise ValueError('generic slug required')
    aws = name=='aws_knowledge'
    url = 'https://knowledge-mcp.global.api.aws' if aws else 'http://127.0.0.1:8765/mcp'
    headers = {'Accept':'application/json, text/event-stream'}
    def rpc(method, params, seq=None):
        payload = dict(jsonrpc='2.0',method=method,params=params)
        if seq:
            payload['id']=seq
        response = requests.post(url,json=payload,headers=headers,timeout=8,allow_redirects=False)
        response.raise_for_status()
        if 'Mcp-Session-Id' in response.headers:
            headers['Mcp-Session-Id']=response.headers['Mcp-Session-Id']
        if seq:
            data = next((x[5:] for x in response.text.splitlines() if x.startswith('data:')),response.text)
            return json.loads(data)['result']
    def fetch(tool, **args):
        result = rpc('tools/call',dict(name=tool,arguments=args),2)
        return '\n'.join(x.get('text','') for x in result['content'])
    rpc('initialize',dict(protocolVersion='2025-03-26',capabilities={},clientInfo=dict(name='k1',version='1')),1)
    rpc('notifications/initialized',{})
    if aws:
        return fetch('aws___search_documentation',search_phrase=slug.replace('_',' '),limit=3)[:2500]
    text = fetch('search_provider_docs',provider_namespace='hashicorp',provider_name='aws',
                 provider_version='6.36.0',service_slug=slug,provider_document_type='resources')
    doc = re.search(r'providerDocID: (\d+)\s+- Title: '+slug+r'\s',text)
    if not doc:
        return 'missing document'
    details = fetch('get_provider_details',provider_doc_id=doc[1])
    return details.split('## Argument Reference')[-1][:4500]


def local(name, code):
    resources = preflight(code)
    if name=='validate_terraform':
        return dict(syntax=True,resources=list(resources))
    if name=='check_security':
        return dict(fatal=security(resources,code))
    cost = estimate(dict(region='us-east-1',prices=RATES),resources)
    return {k:cost[k] for k in ('total','complete','unpriced')}


class Session:
    def __init__(self,key):
        self.key = key
        self.calls = 0
        self.versions = set()

    def invoke(self,name,args):
        reason = args.get('reason','').strip()
        if self.calls>=12 or name not in TOOLS or not reason or '\n' in reason:
            raise ValueError('limit or missing reason')
        self.calls += 1
        start = time.monotonic()
        code = args.get('terraform','')
        slug = args.get('service','')
        digest = hashlib.sha256(code.encode()).hexdigest() if code else None
        try:
            if digest:
                self.versions.add(digest)
            if len(self.versions)>4:
                raise ValueError('repair limit')
            result = docs(name,slug) if name in ('terraform_docs','aws_knowledge') else local(name,code)
            status = 'ok'
        except Exception as exc:
            result = type(exc).__name__
            status = 'error'
        save('tools.jsonl',self.key+'-'+str(self.calls),parent=self.key,tool=name,reason=reason,
             terraform=code,service=slug,digest=digest,result=result,status=status,seconds=round(time.monotonic()-start,3))
        return dict(content=[dict(type='text',text=json.dumps(result))],isError=status!='ok')


@contextmanager
def gateway(key):
    session = Session(key)
    path = '/'+secrets.token_hex(16)
    tools = [dict(name=k,description=v,annotations=dict(readOnlyHint=True,destructiveHint=False,idempotentHint=True,openWorldHint=k in ('terraform_docs','aws_knowledge')),inputSchema=obj(reason=STR,**(
             dict(service=dict(type='string',enum=SERVICES)) if k in ('terraform_docs','aws_knowledge')
             else dict(terraform=STR)))) for k,v in TOOLS.items()]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_POST(self):
            if self.path!=path or int(self.headers['Content-Length'])>100000:
                return self.send_error(403)
            req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if 'id' not in req:
                self.send_response(202)
                self.end_headers()
                return
            answer = dict(jsonrpc='2.0',id=req['id'])
            method = req['method']
            if method=='initialize':
                answer['result']=dict(protocolVersion=req['params']['protocolVersion'],
                        capabilities=dict(tools={}),serverInfo=dict(name='K1',version='1'))
            elif method=='tools/list':
                answer['result']=dict(tools=tools)
            elif method=='tools/call':
                try:
                    answer['result']=session.invoke(req['params']['name'],req['params']['arguments'])
                except ValueError:
                    answer['error']=dict(code=-32602,message='invalid or exhausted')
            else:
                answer['error']=dict(code=-32601,message='unsupported')
            data = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with HTTPServer(('127.0.0.1',0),Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield ['-c',f'mcp_servers.K1.url="http://127.0.0.1:{server.server_port}{path}"',
                   '-c','mcp_servers.K1.required=true']
        finally:
            server.shutdown()
            thread.join()
