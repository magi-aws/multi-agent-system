import copy
import json
import unittest
from unittest.mock import patch

from iac_agent import intake, catalog
from iac_agent.providers import AgentError
from iac_agent.workflow import Workflow


class IntakeTests(unittest.TestCase):
    def test_literal_values_and_latest_topic_answers_are_preserved(self):
        request = 'Tạo VPC 10.21.0.0/16, subnet 10.21.1.0/24 và 10.21.2.0/24, EC2 t3.medium ở Tokyo.'
        facts, sources = intake.literals(request, [
            {'question_id': 'region', 'value': 'Frankfurt'},
            {'question_id': 'region', 'value': 'Ireland'},
            {'question_id': 'ec2_subnet', 'value': '10.21.2.0/24'},
        ])
        self.assertEqual({'region': 'eu-west-1', 'vpc_cidr': '10.21.0.0/16',
            'subnet_cidrs': ['10.21.1.0/24', '10.21.2.0/24'], 'instance_type': 't3.medium',
            'ec2_subnet_cidr': '10.21.2.0/24'}, facts)
        self.assertEqual('answer:1', sources['region']['source'])

    def test_unknown_values_are_not_filled_with_examples(self):
        self.assertEqual({}, intake.literals('Tạo bucket lưu báo cáo.', [])[0])
        facts, _ = intake.literals('Create two EC2 t4g.2xlarge with ami-12345678, bucket named backup-2026.', [])
        self.assertEqual(2, facts['ec2_count'])
        self.assertEqual('t4g.2xlarge', facts['instance_type'])
        self.assertEqual('backup-2026', facts['bucket_name'])
        self.assertEqual(2, intake.literals('Create two isolated EC2 in Oregon.', [])[0]['ec2_count'])

    def test_positive_scope_rules_preserve_negation_and_later_cancellation(self):
        supported = 'Tạo S3 private ở Tokyo, không cần lifecycle, không dùng SSE-KMS, không cần multi-AZ.'
        self.assertEqual([], intake.scope_gaps(supported, []))
        self.assertTrue(intake.scope_gaps('Tạo S3 ở Tokyo; giữ file 30 ngày rồi chuyển Glacier.', []))
        self.assertTrue(intake.scope_gaps('Tạo RDS private ở Ireland.', []))
        self.assertEqual([], intake.scope_gaps('S3 private with lifecycle.', [
            {'question_id': 'requirements', 'value': 'Remove lifecycle'}]))

    def test_access_conflicts_and_missing_access_remain_questions(self):
        self.assertEqual('ambiguous', intake.access('EC2 trong private subnet', []))
        self.assertEqual('connected', intake.access('EC2 with no inbound but allow outbound', []))
        self.assertEqual('conflict', intake.access('EC2 cần truy cập trực tiếp nhưng không public IP', []))
        self.assertEqual('isolated', intake.access('EC2 public', [
            {'question_id': 'public_ip_conflict', 'value': 'Bỏ public IP, giữ EC2 cô lập'}]))

    def test_evidence_repair_receives_specific_diagnostics(self):
        bad = {'facts': {'region': 'ap-southeast-1', 's3': True},
               'evidence': {'region': 'Singapore', 's3': 'S3'}, 'unsupported': []}
        good = {'facts': {'region': 'ap-northeast-1', 's3': True},
                'evidence': {'region': 'Tokyo', 's3': 'S3'}, 'unsupported': []}
        contexts = []
        def generate(prompt, context, validate):
            contexts.append(copy.deepcopy(context))
            return validate(good if len(contexts) == 2 else bad)
        facts, _ = intake.extract('Tạo S3 ở Tokyo', [], generate=generate, mode='evidence')
        self.assertEqual('ap-northeast-1', facts['region'])
        self.assertTrue(contexts[1]['diagnostics'])
        self.assertNotIn('expected', json.dumps(contexts))

    def test_unresolved_evidence_cannot_publish_an_invented_region(self):
        def generate(prompt, context, validate):
            return validate({'facts': {'s3': True, 'region': 'ap-southeast-1'},
                'evidence': {'s3': 'S3', 'region': 'S3'}, 'unsupported': []})
        with self.assertRaises(AgentError):
            intake.extract('Tạo S3', [], generate=generate, mode='evidence')

    def test_hybrid_repairs_literals_and_removes_unrequested_versioning(self):
        request = 'Tạo EC2 t3.medium cô lập và S3 private ở Tokyo.'
        def generate(prompt, context, validate):
            self.assertEqual('t3.medium', context['anchors']['instance_type'])
            return validate({'facts': {'region': 'ap-southeast-1', 'ec2': True, 's3': True,
                'versioning': True, 'vpc_cidr': '10.99.0.0/16'},
                'evidence': {'region': 'Tokyo', 'ec2': 'EC2', 's3': 'S3',
                    'versioning': 'S3', 'vpc_cidr': '10.99.0.0/16'}, 'unsupported': []})
        facts, unsupported = intake.extract(request, [], generate=generate, mode='hybrid')
        self.assertEqual('t3.medium', facts['instance_type'])
        self.assertEqual('ap-northeast-1', facts['region'])
        self.assertNotIn('vpc_cidr', facts)
        self.assertNotIn('versioning', facts)
        self.assertEqual('isolated', facts['access'])
        self.assertEqual([], unsupported)

    def test_hybrid_refuses_explicit_scope_gap_before_calling_a_model(self):
        def unexpected(*args):
            self.fail('A definite unsupported requirement should not need a model call')
        with patch.object(catalog, 'fixture_intake', side_effect=AssertionError('Oracle must not be called')):
            _, unsupported = intake.extract('Tạo S3 public ở Frankfurt.', [], generate=unexpected, mode='hybrid')
        self.assertTrue(unsupported)

    def test_new_workflow_path_does_not_use_fixture_parser(self):
        class Model:
            name = 'test-extractor'
            def generate(self, prompt, context):
                return {'facts': {'s3': True}, 'evidence': {'s3': 'S3'}, 'unsupported': []}
        with patch.object(catalog, 'fixture_intake', side_effect=AssertionError('No fixture oracle')):
            facts, _ = Workflow(model=Model(), intake_mode='hybrid')._intake('Tạo S3 ở Tokyo', [])
        self.assertEqual({'s3': True, 'region': 'ap-northeast-1'}, facts)

    def test_workflow_routes_intake_to_small_model_and_generation_to_main_model(self):
        calls = []
        class Model:
            def __init__(self, name):
                self.name = name
            def generate(self, prompt, context):
                calls.append(self.name)
                return {'ok': True}
        main = Model('main-3b')
        intake_model = Model('intake-0.5b')
        workflow = Workflow(model=main, intake_model=intake_model)
        workflow._generate_intake('intake', {}, lambda value: value)
        workflow._generate('terraform', {}, lambda value: value)
        self.assertEqual(['intake-0.5b', 'main-3b'], calls)
        self.assertEqual('intake-0.5b', workflow._checkpoint_signature()['intake_provider'])

    def test_same_model_checkpoint_signature_remains_compatible(self):
        class Model:
            name = 'main-model'
        signature = Workflow(model=Model())._checkpoint_signature()
        self.assertNotIn('intake_provider', signature)

    def test_invalid_configuration_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'IAC_INTAKE_MODE'):
            Workflow(intake_mode='unknown')

    def test_legacy_checkpoint_compatibility_and_mode_fencing(self):
        self.assertNotIn('intake_mode', Workflow(intake_mode='legacy')._checkpoint_signature())
        self.assertEqual('hybrid', Workflow(intake_mode='hybrid')._checkpoint_signature()['intake_mode'])

    def test_uncertain_latest_region_clears_previous_region(self):
        facts, _ = intake.literals('S3 in Tokyo', [{'question_id': 'region', 'value': 'Chưa quyết định'}])
        self.assertNotIn('region', facts)

    def test_scope_quote_contains_the_gap_in_a_long_request(self):
        request = 'S3 private in Tokyo. ' + ('Thông tin mô tả nghiệp vụ. ' * 30) + 'Cần lifecycle.'
        quote = intake.scope_gaps(request, [])[0]
        self.assertIn('lifecycle', quote)
        self.assertIn(quote, request)

    def test_atomic_uses_choices_and_attaches_real_source_without_model_quotes(self):
        request = 'Create isolated EC2 t3.medium and private S3 in Tokyo. Enable versioning.'
        def generate(prompt, context, validate):
            self.assertIn('clauses', context)
            self.assertEqual('t3.medium', context['anchors']['instance_type'])
            return validate({'resources': ['ec2', 's3'], 'versioning': 'on', 'unsupported': []})
        with patch.object(catalog, 'fixture_intake', side_effect=AssertionError('No oracle')):
            facts, unsupported = intake.extract(request, [], generate=generate, mode='atomic')
        self.assertEqual({'ec2': True, 's3': True, 'versioning': True, 'region': 'ap-northeast-1',
            'instance_type': 't3.medium', 'access': 'isolated'}, facts)
        self.assertEqual([], unsupported)

    def test_atomic_cannot_invent_resources_or_versioning_without_source_terms(self):
        def generate(prompt, context, validate):
            return validate({'resources': ['ec2', 'vpc', 's3'], 'versioning': 'on', 'unsupported': []})
        facts, _ = intake.extract('S3 private ở Tokyo.', [], generate=generate, mode='atomic')
        self.assertEqual({'s3': True, 'region': 'ap-northeast-1'}, facts)

    def test_atomic_rejects_source_id_outside_actual_clauses(self):
        def generate(prompt, context, validate):
            return validate({'resources': ['s3'], 'versioning': 'unspecified', 'unsupported': [999]})
        with self.assertRaises(AgentError):
            intake.extract('S3 private ở Tokyo.', [], generate=generate, mode='atomic')

    def test_clause_split_keeps_ipv4_cidrs_and_region_names(self):
        sources = intake.clauses('VPC 10.1.0.0/16 in N. Virginia. Create isolated EC2.', [])
        self.assertEqual(2, len(sources))
        self.assertIn('10.1.0.0/16 in N. Virginia', sources[0]['text'])

    def test_atomic_malformed_choices_raise_typed_model_error(self):
        for value in [
            {'resources': [{}], 'versioning': 'on', 'unsupported': []},
            {'resources': ['s3'], 'versioning': {}, 'unsupported': []},
            {'resources': ['s3'], 'versioning': 'off', 'unsupported': [True]},
        ]:
            with self.assertRaises(AgentError):
                intake.validate_atomic(value)

    def test_unusual_and_invalid_literals_are_preserved_instead_of_defaulted(self):
        facts, _ = intake.literals('Use 10.92.0.0/16 for VPC, subnet 10.92.1.0/24 in Tokyo.', [])
        self.assertEqual('10.92.0.0/16', facts['vpc_cidr'])
        self.assertEqual(['10.92.1.0/24'], facts['subnet_cidrs'])
        facts, _ = intake.literals('EC2 with ami-notvalid. S3 bucket called a.', [])
        self.assertEqual('ami-notvalid', facts['ami'])
        self.assertEqual('a', facts['bucket_name'])
        quoted, _ = intake.literals('S3 bucket named "invalid-name."', [])
        self.assertEqual('invalid-name.', quoted['bucket_name'])


if __name__ == '__main__':
    unittest.main()
