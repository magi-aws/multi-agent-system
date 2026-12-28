"""Record real OTLP spans on Kaggle, then upload from the credential-owning host."""
import argparse
import base64
from collections import Counter
import hashlib
import gzip
import io
import json
import os
from pathlib import Path
from threading import Lock
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


def trace_events(payload, span_count):
    """Small atomic log frames, safe when multiple GPU workers share stdout."""
    encoded = base64.b64encode(gzip.compress(payload, mtime=0)).decode('ascii')
    digest = hashlib.sha256(payload).hexdigest()
    chunks = [encoded[index:index + 2800] for index in range(0, len(encoded), 2800)]
    return [{'event': 'otel_chunk', 'id': digest, 'index': index, 'total': len(chunks),
             'span_count': span_count, 'payload': chunk} for index, chunk in enumerate(chunks)]


class TraceRecording:
    """Reuse engine instrumentation with a file exporter; no network or credentials."""
    def __init__(self, output, *, stream=False):
        from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
        from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
        from iac_agent import tracing
        from iac_agent.langsmith_otel import LangSmithOtel
        self.path = output / "otel-batches.jsonl"
        self.stream_enabled = stream
        self.count = 0
        self.closed = False
        self.lock = Lock()
        recorder = self
        class FileExporter(SpanExporter):
            def export(self, spans):
                payload = encode_spans(spans).SerializeToString()
                row = {"span_count": len(spans), "sha256": hashlib.sha256(payload).hexdigest(),
                       "payload": base64.b64encode(payload).decode("ascii")}
                with recorder.lock:
                    with recorder.path.open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(row) + "\n")
                    recorder.count += len(spans)
                    if recorder.stream_enabled:
                        for event in trace_events(payload, len(spans)):
                            os.write(1, (json.dumps(event, separators=(',', ':')) + '\n').encode('ascii'))
                return SpanExportResult.SUCCESS
        self.sdk = LangSmithOtel("https://unused.invalid", "", "", exporter=FileExporter(),
                                sanitize=tracing.sanitize)
        self.tracing = tracing
        self.previous_client = tracing.client
        self.previous_env = {key: os.environ.get(key) for key in ("IAC_TRACE_PROVIDER", "IAC_TRACING")}
        os.environ.update(IAC_TRACE_PROVIDER="langsmith", IAC_TRACING="1")
        tracing.client = lambda: self.sdk

    def flush(self):
        self.sdk.flush()

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.sdk.flush()
            self.sdk.shutdown()
        finally:
            self.tracing.client = self.previous_client
            for key, value in self.previous_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args):
        return None


class LangSmithCloud:
    def __init__(self, env):
        from dotenv import dotenv_values
        values = dotenv_values(env)
        endpoint = (values.get("LANGSMITH_ENDPOINT") or "https://api.smith.langchain.com").rstrip("/")
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or parsed.path not in ("", "/api/v1")):
            raise ValueError("Configure an HTTPS LangSmith API origin without embedded credentials.")
        self.origin = f"https://{parsed.netloc}"
        self.ui_origin = self.origin.replace('://api.smith.langchain.com', '://smith.langchain.com').replace('.api.smith.langchain.com', '.smith.langchain.com')
        key = values.get("LANGSMITH_API_KEY") or ""
        if not key or any(char in key for char in "\r\n"):
            raise ValueError("LANGSMITH_API_KEY is missing or invalid.")
        self.headers = {"x-api-key": key}
        if values.get("LANGSMITH_WORKSPACE_ID"):
            self.headers["X-Tenant-Id"] = values["LANGSMITH_WORKSPACE_ID"]
        agent, environment, project = (values.get(name) for name in
            ("LANGSMITH_AGENT_ID", "LANGSMITH_AGENT_ENVIRONMENT", "LANGSMITH_PROJECT"))
        if agent and environment and not project:
            self.headers.update({"Langsmith-Agent-Id": agent, "Langsmith-Agent-Environment": environment})
            resolution = self.read("/api/v1/sessions/resolutions?" + urlencode(
                {"kind": "AGENT", "id": agent, "environment": environment.upper()}))
            self.project_id = resolution["session_id"]
        elif project and not (agent or environment):
            self.headers["Langsmith-Project"] = project
            projects = self.read("/api/v1/sessions?" + urlencode({"name": project}))
            self.project_id = next(item["id"] for item in projects if item["name"] == project)
        else:
            raise ValueError("Select one LangSmith project or registered agent/environment pair.")
        self.dashboard = values.get("IAC_LANGSMITH_DASHBOARD_URL")

    def request(self, path, payload=None, content_type="application/json"):
        headers = {**self.headers, "Content-Type": content_type, "Accept": "application/json"}
        for attempt in range(3):
            try:
                request = Request(self.origin + path, data=payload, headers=headers)
                with build_opener(NoRedirect()).open(request, timeout=30) as response:
                    body = response.read(32 * 1024 * 1024 + 1)
                if len(body) > 32 * 1024 * 1024:
                    raise RuntimeError("LangSmith response exceeds the size limit.")
                return body
            except HTTPError as error:
                status = error.code
                error.close()
                if status not in {408, 429, 500, 502, 503, 504} or attempt == 2:
                    raise RuntimeError(f"LangSmith returned HTTP {status}.") from None
            except OSError:
                if attempt == 2:
                    raise RuntimeError("LangSmith network request failed.") from None
            time.sleep(2 ** attempt)

    def read(self, path, body=None):
        return json.loads(self.request(path, json.dumps(body).encode() if body is not None else None))

    def upload(self, root, receipt_path):
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        acknowledged = set()
        acknowledged_sources = set()
        if receipt_path.exists():
            receipts = [row for line in receipt_path.read_text().splitlines()
                if (row := json.loads(line))["project_id"] == self.project_id and row["origin"] == self.origin]
            acknowledged = {row['sha256'] for row in receipts}
            acknowledged_sources = {digest for row in receipts for digest in row.get('source_sha256s', [])}
        payload = ExportTraceServiceRequest()
        count, uploaded, batches, sources = 0, 0, 0, []
        def send():
            nonlocal count, uploaded, batches, payload, sources
            if not count:
                return
            encoded = payload.SerializeToString()
            digest = hashlib.sha256(encoded).hexdigest()
            if digest not in acknowledged:
                self.request("/otel/v1/traces", encoded, "application/x-protobuf")
                with receipt_path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"sha256": digest, "spans": count,
                        "project_id": self.project_id, "origin": self.origin, 'source_sha256s': sources}) + "\n")
                uploaded += count
                batches += 1
                print(json.dumps({"event": "trace_upload", "spans": uploaded, "batches": batches}), flush=True)
            payload, count, sources = ExportTraceServiceRequest(), 0, []
        files = sorted(root.rglob("otel-batches.jsonl"))
        if not files:
            raise ValueError("No recorded OTLP batches were found.")
        for path in files:
            for line in path.read_text().splitlines():
                row = json.loads(line)
                if row['sha256'] in acknowledged_sources:
                    continue
                encoded = base64.b64decode(row["payload"], validate=True)
                if hashlib.sha256(encoded).hexdigest() != row["sha256"]:
                    raise ValueError("Recorded OTLP batch checksum mismatch.")
                batch = ExportTraceServiceRequest.FromString(encoded)
                if count and (count + row["span_count"] > 150 or payload.ByteSize() + len(encoded) > 1_000_000):
                    send()
                payload.resource_spans.extend(batch.resource_spans)
                count += row["span_count"]
                sources.append(row['sha256'])
        send()
        return {"uploaded_spans": uploaded, "uploaded_batches": batches, "files": len(files)}

    def verify(self, experiment, expected_roots):
        items, cursor = [], None
        for _ in range(30):
            query = {"project_ids": [self.project_id], "page_size": 1000,
                "filter": "eq(thread_id, " + json.dumps(experiment) + ")",
                "selects": ["ID", "NAME", "PARENT_RUN_IDS", "TRACE_ID", "THREAD_ID", "METADATA",
                            "RUN_TYPE", "STATUS", "PROMPT_TOKENS", "COMPLETION_TOKENS", "APP_PATH"]}
            if cursor:
                query["cursor"] = cursor
            result = self.read("/api/v2/runs/query", query)
            items.extend(result["items"])
            cursor = result.get("next_cursor")
            if not cursor:
                break
        roots = [item for item in items if item["name"] == "kaggle.case" and not item.get("parent_run_ids")]
        identifiers = {item["id"] for item in items}
        missing = sorted({parent for item in items for parent in item.get("parent_run_ids", [])} - identifiers)
        roots.sort(key=lambda row: row.get('metadata', {}).get('task') != 'generate')
        llms = [item for item in items if item.get('run_type') == 'llm']
        return {"project_id": self.project_id, "experiment_id": experiment,
            "dashboard_url": self.dashboard, "root_count": len(roots), "expected_roots": expected_roots,
            "span_count": len(items), "pagination_complete": not bool(cursor), "missing_parent_ids": missing,
            "verified": len(roots) == expected_roots and not cursor and not missing,
            "operations": dict(Counter(item["name"] for item in items)),
            "model_input_tokens": sum(item.get('prompt_tokens') or 0 for item in llms),
            "model_output_tokens": sum(item.get('completion_tokens') or 0 for item in llms),
            "root_trace_ids": [item.get('metadata', {}).get('OTEL_TRACE_ID') for item in roots],
            "sample_trace_urls": [self.ui_origin + item['app_path'] for item in roots[:5] if item.get('app_path', '').startswith('/')],
            "sample_roots": roots[:5]}


class LiveRelay:
    """Reassemble, verify and forward original OTLP bytes; never recreate spans."""
    def __init__(self, cloud, receipt_path):
        self.cloud, self.receipt_path = cloud, receipt_path
        self.parts, self.acknowledged = {}, set()
        self.spans = 0
        if receipt_path.exists():
            for line in receipt_path.read_text().splitlines():
                row = json.loads(line)
                if row['project_id'] == cloud.project_id and row['origin'] == cloud.origin:
                    self.acknowledged.update(row.get('source_sha256s', [row['sha256']]))
                    self.spans += row['spans']

    def feed(self, event):
        import re
        if event.get('event') != 'otel_chunk':
            return False
        digest, index, total = event.get('id'), event.get('index'), event.get('total')
        if (not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest)
                or type(index) is not int or type(total) is not int or not 0 <= index < total <= 1000
                or not isinstance(event.get('payload'), str) or len(event['payload']) > 2800):
            raise ValueError('Invalid live trace frame')
        if digest in self.acknowledged:
            return False
        row = self.parts.setdefault(digest, {'total': total, 'span_count': event['span_count'], 'parts': {}})
        if row['total'] != total or row['span_count'] != event['span_count']:
            raise ValueError('Inconsistent live trace frames')
        row['parts'][index] = event['payload']
        if len(row['parts']) != total:
            return False
        compressed = base64.b64decode(''.join(row['parts'][part] for part in range(total)), validate=True)
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
            payload = stream.read(4 * 1024 * 1024 + 1)
        if len(payload) > 4 * 1024 * 1024 or hashlib.sha256(payload).hexdigest() != digest:
            raise ValueError('Live trace checksum or size mismatch')
        self.cloud.request('/otel/v1/traces', payload, 'application/x-protobuf')
        with self.receipt_path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'sha256': digest, 'source_sha256s': [digest],
                'spans': row['span_count'], 'project_id': self.cloud.project_id, 'origin': self.cloud.origin}) + '\n')
        self.acknowledged.add(digest)
        self.spans += row['span_count']
        del self.parts[digest]
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--experiment")
    parser.add_argument("--expected-roots", type=int)
    args = parser.parse_args()
    cloud = LangSmithCloud(args.env)
    if args.check:
        print(json.dumps({"connected": True, "project_id": cloud.project_id, "dashboard_url": cloud.dashboard}))
        return
    if not (args.input and args.out and args.experiment and args.expected_roots):
        parser.error("Upload requires --input, --out, --experiment and --expected-roots.")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    uploaded = cloud.upload(args.input, args.out.with_suffix(".uploads.jsonl"))
    expected_reports = []
    if (args.input / 'comparison.json').is_file():
        comparison = json.loads((args.input / 'comparison.json').read_text())
        expected_reports = [json.loads((args.input / (mode['mode'] + '.json')).read_text())
                            for mode in comparison['modes']]
    elif (args.input / 'full.json').is_file():
        expected_reports = [json.loads((args.input / 'full.json').read_text())]
    for attempt in range(10):
        report = cloud.verify(args.experiment, args.expected_roots)
        if expected_reports:
            report['trace_ids_match_report'] = set(report['root_trace_ids']) == {
                row['trace_id'] for expected in expected_reports for row in expected['cases']}
            report['model_calls_match_report'] = report['operations'].get('model.generate', 0) == sum(
                expected['model_calls'] for expected in expected_reports)
            report['verified'] = report['verified'] and report['trace_ids_match_report'] and report['model_calls_match_report']
        if report["verified"]:
            break
        if attempt < 9:
            time.sleep(5)
    report.update(uploaded)
    if report['operations'].get('model.generate'):
        sample = cloud.read('/api/v2/runs/query', {'project_ids': [cloud.project_id], 'page_size': 1,
            'filter': 'and(eq(thread_id, ' + json.dumps(args.experiment) + '), eq(name, "model.generate"))',
            'selects': ['ID', 'NAME', 'INPUTS', 'OUTPUTS', 'PROMPT_TOKENS', 'COMPLETION_TOKENS', 'APP_PATH', 'METADATA']})
        report['model_sample'] = sample['items'][0] if sample.get('items') else None
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["verified"]:
        raise SystemExit("Trace upload accepted, but full cloud readback is not verified yet.")


if __name__ == "__main__":
    main()
