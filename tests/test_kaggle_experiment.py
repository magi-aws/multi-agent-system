"""Validate the real pilot bundle and grading boundaries without a GPU or network."""
import importlib.util
import base64
import json
import os
from pathlib import Path
import tempfile
import sys
import subprocess
import unittest
from unittest.mock import patch
import zipfile

from iac_agent import cloudformation
from iac_agent.evaluation.runner import evaluate
from iac_agent.workflow import Workflow


ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location("kaggle_pilot_" + name,
        ROOT / "experiments/kaggle-local-model" / (name + ".py"))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


class KagglePilotTests(unittest.TestCase):
    def test_kaggle_runpy_bootstrap_resolves_helpers_without_pythonpath(self):
        for name in ('launch.py', 'run.py'):
            path = str(ROOT / 'experiments/kaggle-local-model' / name)
            code = 'import runpy,sys;sys.argv=[' + repr(path) + ',"--help"];runpy.run_path(' + repr(path) + ',run_name="__main__")'
            result = subprocess.run([sys.executable, '-I', '-c', code], text=True, capture_output=True)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn('--harnesses', result.stdout)

    def test_cloned_enforcer_accepts_vietnamese_and_blocks_wrong_intake_types(self):
        harness = module('harness')
        vendor = ROOT / 'experiments/kaggle-local-model/vendor-lmfe'
        with patch.object(sys, 'path', [str(vendor), *sys.path]):
            from lmformatenforcer import JsonSchemaParser, CharacterLevelParserConfig
            schema = harness.schema_for('intake', {'request': 'Tạo S3', 'answers': []})
            def accepts(value):
                text = json.dumps(value, ensure_ascii=False)
                parser = JsonSchemaParser(schema, CharacterLevelParserConfig(
                    alphabet=''.join(dict.fromkeys(''.join(chr(i) for i in range(32, 127)) + text))))
                for character in text:
                    if character not in parser.get_allowed_characters():
                        return False
                    parser = parser.add_character(character)
                return parser.can_end()
            self.assertTrue(accepts({'facts': {'s3': True}, 'unsupported': ['Yêu cầu lưu trữ khác']}))
            self.assertTrue(accepts({'facts': {'region': None}, 'unsupported': []}))
            self.assertFalse(accepts({'facts': {'s3': 'true'}, 'unsupported': []}))
            self.assertFalse(accepts({'facts': {'region': ''}, 'unsupported': []}))
            self.assertFalse(accepts({'facts': {'invented_key': True}, 'unsupported': []}))
            self.assertFalse(accepts({'facts': {}, 'unsupported': 'lifecycle'}))

    def test_harness_constraints_do_not_supply_expected_answers(self):
        harness = module('harness')
        from jsonschema import validate
        schema = harness.schema_for('intake', {'request': 'S3', 'answers': []})
        validate({'facts': {}, 'unsupported': []}, schema)
        validate({'facts': {'region': 'not-a-real-region', 'ec2_count': 25}, 'unsupported': []}, schema)
        example = {'region': 'ap-southeast-1', 'versioning': True, 'instance_type': 't3.micro',
                   'vpc_cidr': None, 'subnet_cidrs': []}
        writer_schema = harness.schema_for('writer', {'binding_example': example})
        validate({**example, 'region': 'us-east-1', 'versioning': False, 'instance_type': 't3.medium'}, writer_schema)
        self.assertEqual([('full', 'full', 'baseline'), ('full_lmfe', 'full', 'lmfe')],
                         harness.report_modes(['full'], ['baseline', 'lmfe']))
        schema = harness.schema_for('intake', {'request': 'S3', 'answers': [], 'intake_mode': 'hybrid'})
        validate({'facts': {'s3': True}, 'evidence': {'s3': 'S3'}, 'unsupported': []}, schema)
        from jsonschema import ValidationError
        with self.assertRaises(ValidationError):
            validate({'facts': {'s3': True, 'region': 'ap-southeast-1'},
                      'evidence': {'s3': 'S3'}, 'unsupported': []}, schema)

    def test_redesign_development_and_holdout_cases_are_disjoint_and_explicit(self):
        author = module('make_intake_sets')
        dev, holdout = author.build_sets()
        self.assertEqual((54, 90), (len(dev), len(holdout)))
        self.assertFalse({row['id'] for row in dev} & {row['id'] for row in holdout})
        self.assertEqual(24, sum(row['id'].startswith('INTAKE-DEV') for row in dev))
        self.assertEqual(30, sum(row['id'].startswith('INTAKE-HOLD') for row in holdout))
        self.assertTrue(all(isinstance(row['expected'], dict) for row in dev + holdout))

    def test_harness_bundle_pins_cloned_sources_and_survives_kaggle_expansion(self):
        prepare, runner = module('prepare'), module('run')
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'build'
            manifest = prepare.build(output, 'example', 'harness-test', 'local', shards=2,
                harnesses=['baseline', 'lmfe', 'lmfe_checklist'], trace_stream=True)
            data = output / 'dataset'
            self.assertEqual('48d4708f097846bff957c98986bc4f1561024c25', manifest['harness_provenance']['commit'])
            self.assertIn('LMFE-LICENSE.txt', manifest['helper_hashes'])
            self.assertIn('lmformatenforcer/jsonschemaparser.py', manifest['source_hashes'])
            self.assertEqual(manifest, runner.verify_inputs(data))
            with zipfile.ZipFile(data / 'magi-engine.zip') as archive:
                archive.extractall(data / 'magi-engine')
            (data / 'magi-engine.zip').unlink()
            rebuilt = prepare.materialize_inputs(data, Path(directory) / 'staging')
            self.assertEqual(manifest, runner.verify_inputs(rebuilt))
            (rebuilt / 'harness-provenance.json').write_text('tampered')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                runner.verify_inputs(rebuilt)

    def test_selection_is_reproducible_and_passes_independent_fixture_oracle(self):
        prepare = module("prepare")
        cases = json.loads((ROOT / "eval/system-1000.json").read_text())
        selected = prepare.select_cases(cases)
        self.assertEqual(selected, prepare.select_cases(cases))
        self.assertEqual(30, len({case["id"] for case in selected}))
        self.assertEqual({"easy": 10, "medium": 10, "hard": 10},
            dict(prepare.Counter(case["level"] for case in selected)))
        report = evaluate(selected, Workflow())
        self.assertEqual(30, report["behavior_passed"])

    def test_upload_contains_only_explicit_sources_and_detects_changed_inputs(self):
        prepare, runner = module("prepare"), module("run")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "build"
            manifest = prepare.build(output, "example", "magi-aws-local-model-pilot-20261213", "Qwen/Qwen2.5-3B-Instruct")
            self.assertEqual(manifest, runner.verify_inputs(output / "dataset"))
            metadata = json.loads((output / "kernel/kernel-metadata.json").read_text())
            self.assertTrue(metadata["is_private"])
            with zipfile.ZipFile(output / "dataset/magi-engine.zip") as archive:
                self.assertTrue(all(name.startswith("iac_agent/") and name.endswith(".py") for name in archive.namelist()))
                self.assertFalse(any(".env" in name or "__pycache__" in name for name in archive.namelist()))
            (output / "dataset/cases.json").write_text("[]")
            with self.assertRaisesRegex(ValueError, "checksum"):
                runner.verify_inputs(output / "dataset")

    def test_paired_model_routing_build_uses_same_development_cases(self):
        prepare = module("prepare")
        cases_file = ROOT / "eval/intake-dev.json"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "build"
            manifest = prepare.build(output, "example", "routing-test", "Qwen/Qwen2.5-3B-Instruct",
                intake_model="Qwen/Qwen2.5-0.5B-Instruct", shards=2, modes=["full"],
                max_seconds=1200, cases_file=cases_file)
            self.assertEqual(54, len(manifest["selected_ids"]))
            notebook = json.loads((output / "kernel/pilot.ipynb").read_text())
            execute = "".join(notebook["cells"][-1]["source"])
            self.assertIn("--intake-model", execute)
            self.assertIn("Qwen/Qwen2.5-0.5B-Instruct", execute)
            self.assertIn("--intake-revision", execute)
            self.assertFalse(manifest["fixture_gate"])

    def test_routing_comparison_reports_quality_changes_by_shared_case_id(self):
        launch = module("launch")
        def report(cases, rate):
            return {"modes": [{"mode": "full", "model_calls": 4, "model_usage": {},
                               "behavior_pass_rate": rate}], "case_results": {"full": cases},
                    "environment": [], "elapsed_seconds": 20}
        control = report([{"id": "a", "passed": True, "status": "SUCCEEDED"},
                          {"id": "b", "passed": False, "status": "FAILED"}], 0.5)
        routed = report([{"id": "a", "passed": False, "status": "FAILED"},
                         {"id": "b", "passed": False, "status": "FAILED"}], 0.0)
        result = launch.routing_comparison(control, routed)
        self.assertEqual(2, result["paired"]["full"]["matched_cases"])
        self.assertEqual(["a"], [row["id"] for row in result["paired"]["full"]["changed_pass_results"]])
        self.assertFalse(result["aws_deployment_tested"])

    def test_fixture_baseline_never_counts_as_local_model_quality(self):
        runner = module("run")
        rows = [{"id": "inspect", "task": "inspect", "level": "easy", "passed": True,
                 "error_code": None, "elapsed_ms": 10},
                {"id": "generate", "task": "generate", "level": "easy", "passed": False,
                 "error_code": "MODEL_OUTPUT_INVALID", "elapsed_ms": 100}]
        summary = runner.summarize("full", rows, [], 30)
        self.assertFalse(summary["complete"])
        self.assertEqual((1, 0), (summary["model_cases_total"], summary["model_cases_passed"]))

    def test_kaggle_expanded_zip_reconstructs_the_exact_verified_bundle(self):
        prepare, runner = module("prepare"), module("run")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "build"
            manifest = prepare.build(output, "example", "magi-aws-local-model-pilot-20261213", "local-model")
            dataset = output / "dataset"
            with zipfile.ZipFile(dataset / "magi-engine.zip") as archive:
                archive.extractall(dataset / "magi-engine")
            (dataset / "magi-engine.zip").unlink()
            rebuilt = prepare.materialize_inputs(dataset, Path(directory) / "staging")
            self.assertEqual(manifest, runner.verify_inputs(rebuilt))

    def test_full_corpus_shards_merge_without_missing_or_duplicate_cases(self):
        prepare, launch = module("prepare"), module("launch")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "build"
            manifest = prepare.build(output, "example", "magi-full-test", "local-model", selection="all", shards=2, trace=True)
            cases = json.loads((output / "dataset/cases.json").read_text())
            self.assertEqual(1000, len(cases))
            self.assertEqual(1000, len(manifest['selected_ids']))
            result = Path(directory) / "results"
            linted = {}

            def lint_once(document):  # A thousand requests share few templates; cfn-lint takes a second for each.
                template = cloudformation.render(document)
                if template not in linted:
                    linted[template] = cloudformation.artifacts(document, template)
                return linted[template]
            for index in range(2):
                folder = result / f"shard-{index:02}"
                folder.mkdir(parents=True)
                with patch("iac_agent.workflow.artifacts", lint_once):
                    report = evaluate(cases[index::2], Workflow())
                self.assertEqual(500, report['behavior_passed'])
                (folder / "full.json").write_text(json.dumps(report))
                (folder / "environment.json").write_text(json.dumps({'experiment_id': 'test'}))
                (folder / "model-calls.jsonl").write_text('')
            merged = launch.merge(output / 'dataset', result, ['full'], 2, 1)
            self.assertTrue(merged['complete'])
            self.assertEqual(1000, merged['modes'][0]['total'])
            self.assertEqual(1000, merged['modes'][0]['behavior_passed'])
            report = json.loads((result / 'shard-01/full.json').read_text())
            report['cases'][0]['id'] = cases[0]['id']
            (result / 'shard-01/full.json').write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                launch.merge(output / 'dataset', result, ['full'], 2, 1)

    def test_comparison_keeps_paired_harness_variants_separate(self):
        prepare, launch, harness = module('prepare'), module('launch'), module('harness')
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'build'
            prepare.build(output, 'example', 'harness-merge-test', 'local',
                          harnesses=['baseline', 'lmfe', 'lmfe_checklist'])
            cases = json.loads((output / 'dataset/cases.json').read_text())
            labels = [label for label, _, _ in harness.report_modes(['full'], harness.VARIANTS)]
            result = Path(directory) / 'results'
            for index in range(2):
                folder = result / f'shard-{index:02}'
                folder.mkdir(parents=True)
                report = evaluate(cases[index::2], Workflow())
                for label in labels:
                    (folder / (label + '.json')).write_text(json.dumps(report))
                (folder / 'environment.json').write_text(json.dumps({'experiment_id': 'paired'}))
                (folder / 'model-calls.jsonl').write_text('')
            merged = launch.merge(output / 'dataset', result, labels, 2, 1)
            self.assertTrue(merged['complete'])
            self.assertEqual(labels, [row['mode'] for row in merged['modes']])
            for label in labels:
                rows = json.loads((result / (label + '.json')).read_text())['cases']
                self.assertEqual(set(case['id'] for case in cases), set(row['id'] for row in rows))
            for label, failed_index in [('full', 0), ('full_lmfe', 1)]:
                path = result / (label + '.json')
                report = json.loads(path.read_text())
                report['cases'][failed_index]['passed'] = False
                report['behavior_passed'] -= 1
                path.write_text(json.dumps(report))
            analysis = module('compare_harness').compare(result)
            lmfe = analysis['variants'][1]
            self.assertEqual([sorted(case['id'] for case in cases)[0]], lmfe['improved_ids'])
            self.assertEqual([sorted(case['id'] for case in cases)[1]], lmfe['regressed_ids'])
            self.assertEqual(0, lmfe['delta_percentage_points'])
            path = result / 'full_lmfe.json'
            report = json.loads(path.read_text())
            report['cases'].pop()
            path.write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, 'same unique case IDs'):
                module('compare_harness').compare(result)

    def test_otlp_file_preserves_parent_tree_usage_and_redacts_credentials(self):
        trace_io = module('trace_io')
        from iac_agent import tracing
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        previous_client = tracing.client
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'TEST_API_KEY': 'example-secret-value'}):
            folder = Path(directory)
            recording = trace_io.TraceRecording(folder)
            try:
                with tracing.span('kaggle.case', root=True, session_id='test-thread'):
                    with tracing.span('model.generate', 'generation', input={'prompt': 'example-secret-value'}, model='local-test') as item:
                        tracing.record_model_usage(input_tokens=10, output_tokens=3)
                        item.update(output={'facts': {'s3': True}})
            finally:
                recording.close()
            self.assertIs(previous_client, tracing.client)
            rows = [json.loads(line) for line in recording.path.read_text().splitlines()]
            spans = [span for row in rows
                     for resource in ExportTraceServiceRequest.FromString(base64.b64decode(row['payload'])).resource_spans
                     for scope in resource.scope_spans for span in scope.spans]
            self.assertEqual(2, len(spans))
            root = next(span for span in spans if span.name == 'kaggle.case')
            llm = next(span for span in spans if span.name == 'model.generate')
            self.assertEqual(root.span_id, llm.parent_span_id)
            self.assertEqual(root.trace_id, llm.trace_id)
            self.assertGreater(llm.end_time_unix_nano, llm.start_time_unix_nano)
            attributes = {item.key:item.value for item in llm.attributes}
            self.assertEqual(10, attributes['gen_ai.usage.input_tokens'].int_value)
            self.assertEqual(3, attributes['gen_ai.usage.output_tokens'].int_value)
            self.assertNotIn('example-secret-value', attributes['input.value'].string_value)
            self.assertIn('REDACTED', attributes['input.value'].string_value)
            cloud = object.__new__(trace_io.LangSmithCloud)
            cloud.origin, cloud.project_id = 'https://example.invalid', 'test-project'
            sent = []
            cloud.request = lambda path, payload, content_type: sent.append((path, payload, content_type)) or b'{}'
            receipt = folder / 'uploads.jsonl'
            self.assertEqual(2, cloud.upload(folder, receipt)['uploaded_spans'])
            self.assertEqual('/otel/v1/traces', sent[0][0])
            self.assertEqual('application/x-protobuf', sent[0][2])
            self.assertEqual(0, cloud.upload(folder, receipt)['uploaded_spans'])

    def test_live_relay_reassembles_interleaved_frames_and_deduplicates_final_upload(self):
        trace_io = module('trace_io')
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        request = ExportTraceServiceRequest()
        span = request.resource_spans.add().scope_spans.add().spans.add(name='model.generate')
        span.trace_id, span.span_id = bytes.fromhex('11' * 16), bytes.fromhex('22' * 8)
        span.attributes.add(key='input.value').value.string_value = os.urandom(12000).hex()
        payload = request.SerializeToString()
        frames = trace_io.trace_events(payload, 1)
        self.assertGreater(len(frames), 1)
        self.assertTrue(all(len((json.dumps(frame)+'\n').encode()) < 4096 for frame in frames))
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            cloud = object.__new__(trace_io.LangSmithCloud)
            cloud.origin, cloud.project_id = 'https://example.invalid', 'test-project'
            sent = []
            cloud.request = lambda path, body, content_type: sent.append(body) or b'{}'
            receipt = folder / 'live.uploads.jsonl'
            relay = trace_io.LiveRelay(cloud, receipt)
            for frame in reversed(frames):
                relay.feed(frame)
            self.assertEqual([payload], sent)
            for frame in frames:
                self.assertFalse(relay.feed(frame))
            resumed = trace_io.LiveRelay(cloud, receipt)
            self.assertFalse(resumed.feed(frames[0]))
            self.assertEqual(1, resumed.spans)
            (folder / 'otel-batches.jsonl').write_text(json.dumps({'span_count':1,
                'sha256':frames[0]['id'],'payload':base64.b64encode(payload).decode()})+'\n')
            self.assertEqual(0, cloud.upload(folder,receipt)['uploaded_spans'])
            self.assertEqual(1, len(sent))

    def test_file_recording_does_not_emit_live_frames_without_opt_in(self):
        trace_io = module('trace_io')
        from iac_agent import tracing
        with tempfile.TemporaryDirectory() as directory, patch('os.write') as write:
            recording = trace_io.TraceRecording(Path(directory))
            with tracing.span('file-only-test', root=True):
                pass
            recording.close()
            self.assertEqual(1, recording.count)
            write.assert_not_called()

