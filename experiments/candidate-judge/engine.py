"""Capture the fixture service's own OTLP spans locally before any remote export."""
import gzip
import http.server
import socket
import sys
import threading
import uuid

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
import requests

from calls import OUT, PILOT, os, record, save, subprocess, tempfile, time


class Collector(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers['Content-Length']))
        data = ExportTraceServiceRequest.FromString(
            gzip.decompress(raw) if self.headers.get('Content-Encoding') == 'gzip' else raw)
        for resource in data.resource_spans:
            for scope in resource.scope_spans:
                for span in scope.spans:
                    fields = {a.key: a.value for a in span.attributes}
                    record('engine-spans.jsonl', trace=span.trace_id.hex(), id=span.span_id.hex(),
                           parent=span.parent_span_id.hex(), name=span.name, status=span.status.code,
                           args=fields['input.value'].string_value if 'input.value' in fields else None,
                           seconds=(span.end_time_unix_nano-span.start_time_unix_nano)/1e9,
                           version='fixture-v1', retry=0, tokens=0)
        self.send_response(200)
        self.end_headers()


def run(spec, url):
    key = spec['id']
    trace = uuid.uuid4().hex
    headers = {'traceparent': f'00-{trace}-0123456789abcdef-01', 'X-Magi-Session-ID': trace}
    def send(path, body=None):
        start = time.monotonic()
        res = requests.request('POST' if body else 'GET', url+path, json=body, headers=headers, timeout=10)
        record('engine.jsonl', trace=trace, parent='generate', key=key, version='fixture-v1',
               args=[path, body], status=res.status_code, seconds=time.monotonic()-start, retry=0, tokens=0)
        res.raise_for_status()
        return res.text if path.endswith('.tf') else res.json()

    path = '/api/v1/runs'
    path += '/' + send(path, {'text': spec['request']})['run_id']
    choices = {'website_region':spec['region'], 'website_size':'t3.micro','website_delivery':'prepare',
               'region':spec['region'], 'website_application':'Trang giới thiệu'}
    if key == 'file-01':
        choices.update(workload='S3 private, versioning')
    questions = []
    for _ in range(60):
        time.sleep(.16)
        state = send(path)
        if state['status'] == 'WAITING_FOR_INPUT':
            q = state['question_set']['questions'][0]
            topic = q['id']
            questions.append([topic, q['prompt']])
            if topic not in choices or len(questions)>6:
                break
            send(path+'/answers', {'question_set_id':state['question_set']['id'],
                 'expected_run_version':state['run_version'],
                 'answers':[{'question_id':topic, 'value':choices[topic]}]})
        elif state['status'] in ('SUCCEEDED','FAILED'):
            break
    result = dict(author='engine', not_for_training=True, key=key, trace=trace,
                  questions=questions, status=state['status'])
    if state['status']=='SUCCEEDED':
        result.update(terraform=send(path+'/artifacts/main.tf'), architecture='EC2 HTTP + SSM' if key!='file-01' else 'S3',
                      response=state['messages'][-1].get('text',''))
    print(key, state['status'], questions, flush=True)
    save(OUT/(key+'-engine.json'),result)


def main():
    with tempfile.TemporaryDirectory() as directory, http.server.HTTPServer(('127.0.0.1',0), Collector) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port = sock.getsockname()[1]
        env = dict(PATH=os.environ['PATH'], HOME=directory, PYTHONDONTWRITEBYTECODE='1',
                   PYTHON_DOTENV_DISABLED='1', IAC_DEPLOYMENT_ENABLED='0', IAC_VALIDATION='catalog',
                   IAC_LLM_PROVIDER='fixture', IAC_INTAKE_LLM_PROVIDER='fixture', IAC_COST_PROVIDER='disabled',
                   IAC_TRACE_PROVIDER='langsmith', IAC_TRACING='1', LANGSMITH_PROJECT='magi-candidate-judge',
                   LANGSMITH_API_KEY='local-only', LANGSMITH_ENDPOINT='http://127.0.0.1:'+str(server.server_port))
        url = 'http://127.0.0.1:'+str(port)
        with subprocess.Popen([sys.executable, '-m', 'iac_agent','--port', str(port)], cwd=directory,
                              env=env) as proc:
            try:
                for _ in range(80):
                    try:
                        if requests.get(url+'/healthz',timeout=1).ok:
                            break
                    except requests.ConnectionError:
                        time.sleep(.15)
                for spec in PILOT:
                    if not (OUT/(spec['id']+'-engine.json')).exists():
                        run(spec,url)
            finally:
                time.sleep(1.3)
                proc.terminate()
                proc.wait(10)
                server.shutdown()


if __name__ == '__main__':
    main()
