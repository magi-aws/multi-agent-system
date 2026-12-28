"""Prompt experiments retain the extraction contract and isolate downstream calls."""
import importlib.util
import json
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

from iac_agent import catalog


ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'experiments/kaggle-local-model' / (name + '.py'))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class PromptExperimentTests(unittest.TestCase):
    def test_partition_scoring_keeps_holdout_separate_and_rejects_overlap(self):
        splitter = module('split_prompt')
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)/'source'
            source.mkdir()
            shard = source/'shard-00'
            shard.mkdir()
            modes = ['full_lmfe', 'full_prompt_legacy_fewshot_lmfe']
            cases = [{'id': str(i), 'passed': True, 'status': 'SUCCEEDED', 'task': 'generate',
                      'level': 'hard', 'model_calls': 1, 'error_code': None, 'elapsed_ms': 10} for i in range(4)]
            (source/'comparison.json').write_text(json.dumps({'complete': True, 'experiment_id': 'test',
                'environment': [], 'modes': [{'mode': name} for name in modes]}))
            for name in modes:
                (source/(name+'.json')).write_text(json.dumps({'cases': cases}))
            calls = [{'case_id': case['id'], 'mode': mode, 'stage': 'REQUIREMENTS', 'status': 'ok',
                      'elapsed_seconds': 0.01, 'input_tokens': 10, 'output_tokens': 3}
                     for mode in modes for case in cases]
            (shard/'model-calls.jsonl').write_text('\n'.join(json.dumps(row) for row in calls)+'\n')
            manifest = {'selected_ids': ['0','1','2','3'], 'evaluation_partitions': {
                'dev': {'ids': ['0','1']}, 'holdout': {'ids': ['2','3']}}}
            splitter.split(source, Path(directory)/'split', manifest)
            for name, expected in [('dev', {'0','1'}), ('holdout', {'2','3'})]:
                report = json.loads((Path(directory)/'split'/name/'full_lmfe.json').read_text())
                self.assertEqual(expected, {row['id'] for row in report['cases']})
                self.assertEqual((2,2), (report['total'], report['model_calls']))
            manifest['evaluation_partitions']['holdout']['ids'] = ['1','2','3']
            with self.assertRaisesRegex(ValueError, 'overlap'):
                splitter.split(source, Path(directory)/'bad', manifest)

    def test_prompt_selection_uses_matching_decoding_control(self):
        with patch.object(sys, 'path', [str(ROOT/'experiments/kaggle-local-model'), *sys.path]):
            compare = module('compare_prompt')
        def report(passed):
            return {'total': 4, 'behavior_passed': passed, 'model_cases_total': 4,
                    'model_cases_passed': passed, 'false_success_ids': [], 'errors': {},
                    'model_calls': 4, 'case_wall_seconds_sum': 4, 'model_stages': {},
                    'by_task': {'generate': {'total': 1, 'passed': 1}},
                    'cases': [{'id': str(i), 'passed': i < passed,
                               'status': 'SUCCEEDED' if i < passed else 'WAITING_FOR_INPUT'} for i in range(4)]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reports = {'full': report(2), 'full_lmfe': report(3), 'full_prompt_fewshot_lmfe': report(3)}
            (root/'comparison.json').write_text(json.dumps({'complete': True, 'experiment_id': 'test',
                'modes': [{'mode': name} for name in reports]}))
            for name, value in reports.items():
                (root/(name+'.json')).write_text(json.dumps(value))
            self.assertIsNone(compare.analyze(root)['selected_mode'])
            (root/'full_prompt_fewshot_lmfe.json').write_text(json.dumps(report(4)))
            self.assertEqual('full_prompt_fewshot_lmfe', compare.analyze(root)['selected_mode'])
            (root/'comparison.json').write_text(json.dumps({'complete': True, 'experiment_id': 'test',
                'modes': [{'mode': name} for name in reports if name != 'full']}))
            result = compare.analyze(root)
            self.assertEqual('full_lmfe', result['baseline_mode'])
            self.assertEqual('full_prompt_fewshot_lmfe', result['selected_mode'])

    def test_demonstrations_obey_real_contract_and_do_not_copy_evaluation_prompts(self):
        prompting = module('prompting')
        evaluation_prompts = {row['prompt'] for name in ['intake-dev.json', 'intake-holdout.json']
                              for row in json.loads((ROOT / 'eval' / name).read_text()) if 'prompt' in row}
        for user, assistant in prompting.EXAMPLES:
            with self.subTest(request=user['request']):
                self.assertNotIn(user['request'], evaluation_prompts)
                facts, unsupported = catalog.parse_intake(assistant)
                self.assertEqual(assistant, {'facts': facts, 'unsupported': unsupported})

    def test_fewshot_messages_end_with_actual_request_and_keep_example_roles(self):
        prompting = module('prompting')
        context = {'request': 'S3 ở Tokyo', 'answers': []}
        messages = prompting.chat_messages(prompting.INSTRUCTION, context, 'prompt_fewshot_lmfe')
        self.assertEqual('system', messages[0]['role'])
        self.assertEqual(['user', 'assistant'] * len(prompting.EXAMPLES),
                         [row['role'] for row in messages[1:-1]])
        self.assertEqual(context, json.loads(messages[-1]['content']))
        self.assertEqual(2, len(prompting.chat_messages(prompting.INSTRUCTION, context, 'prompt_instruction')))
        self.assertEqual('original', prompting.extraction_prompt('original', context, 'prompt_legacy_fewshot_lmfe'))
        self.assertEqual(len(messages), len(prompting.chat_messages('original', context, 'prompt_legacy_fewshot_lmfe')))

    def test_prompt_changes_leave_clarification_planner_writer_and_old_variants_alone(self):
        prompting = module('prompting')
        contexts = [{'request': 'S3', 'answers': [], 'pending_question': {'id': 'region'}},
                    {'requirements': {'s3': True}}, {'binding_example': {'region': 'eu-west-1'}}]
        for context in contexts:
            self.assertEqual('original', prompting.extraction_prompt('original', context, 'prompt_fewshot_lmfe'))
            self.assertEqual(2, len(prompting.chat_messages('original', context, 'prompt_fewshot_lmfe')))
        self.assertEqual('original', prompting.extraction_prompt('original', {'request': 'S3', 'answers': []}, 'lmfe'))

    def test_decoding_controls_are_independent_of_prompt_style(self):
        harness = module('harness')
        for variant in ('baseline', 'prompt_instruction', 'prompt_fewshot'):
            self.assertFalse(harness.uses_constraints(variant))
        for variant in ('lmfe', 'intake_atomic', 'prompt_instruction_lmfe', 'prompt_fewshot_lmfe'):
            self.assertTrue(harness.uses_constraints(variant))

    def test_bundle_checksums_cover_prompt_examples(self):
        prepare, runner = module('prepare'), module('run')
        with tempfile.TemporaryDirectory() as directory:
            manifest = prepare.build(Path(directory) / 'build', 'example', 'prompt-test', 'local',
                modes=['full'], cases_file=ROOT/'eval/intake-dev.json',
                harnesses=['baseline', 'lmfe', 'prompt_fewshot_lmfe'])
            data = Path(directory) / 'build/dataset'
            self.assertIn('prompting.py', manifest['helper_hashes'])
            self.assertEqual(manifest, runner.verify_inputs(data))
            (data / 'prompting.py').write_text('changed examples')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                runner.verify_inputs(data)
