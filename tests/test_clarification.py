"""Question wording uses the model; domain identity and evidence remain unchanged."""

import copy
import unittest
from unittest.mock import Mock

from iac_agent.clarification import clarify, parse
from iac_agent.providers import AgentError
from iac_agent.workflow import Workflow


class ClarificationTests(unittest.TestCase):
    def test_catalog_questions_follow_latest_user_language(self):
        for request, answer, expected in [
            ('Tạo EC2', 'Tokyo', 'Máy EC2'),
            ('Tao EC2', 'Tokyo', 'Máy EC2'),
            ('Create EC2', 'Tokyo', 'Does the EC2'),
            ('Tạo EC2', 'Please use Tokyo', 'Does the EC2'),
            ('Create EC2', 'Tôi chọn Tokyo', 'Máy EC2'),
        ]:
            with self.subTest(request=request, answer=answer):
                result = Workflow().run(request, [{'question_id': 'region', 'value': answer}], lambda *_: None)
                pending = result['questions'][0]
                self.assertEqual('ec2_access', pending['id'])
                self.assertIn(expected, pending['prompt'])
                self.assertEqual('Máy cô lập, không inbound, không NAT', pending['options'][0]['value'])

    def test_unsupported_workload_explains_next_steps_in_reply_language(self):
        for lang, reason in [('en', 'For example'), ('vi', 'Mục đích')]:
            with self.subTest(language=lang):
                result = Workflow().run('Create an API', [], lambda *_: None, language=lang)
                self.assertIn(reason, result['questions'][0]['reason'])

    def test_reply_language_cannot_change_terraform(self):
        for request, answers in [
            ('Create S3 with versioning in Tokyo', []),
            ('Create a website server', [
                {'question_id': 'website_application', 'value': 'Node.js'},
                {'question_id': 'website_region', 'value': 'Tokyo'},
                {'question_id': 'website_size', 'value': 't3.small'},
                {'question_id': 'website_delivery', 'value': 'prepare'},
            ]),
        ]:
            with self.subTest(request=request):
                en, vi = [Workflow().run(request, answers, lambda *_: None, language=lang) for lang in ('en', 'vi')]
                self.assertEqual(en['files']['main.tf'], vi['files']['main.tf'])
                self.assertEqual(en['report']['candidate_sha256'], vi['report']['candidate_sha256'])
                if answers:
                    for result in (en, vi):
                        self.assertIn('Tokyo (ap-northeast-1)', result['assistant_message'])
                    self.assertIn('Chưa có gì được tạo trên AWS', vi['assistant_message'])
                    self.assertIn('No AWS resources were created', en['assistant_message'])

    def test_live_workflow_passes_actual_request_answers_and_catalog_to_wording(self):
        model = Mock(name='model')
        model.name = 'test-provider'
        model.generate.side_effect = [
            {'facts': {'application': 'Python reporting portal', 'region': 'eu-central-1'},
             'additional_requirements': []},
            {'prompt': 'Which initial server would you like for the reporting portal?',
             'reason': 'The reporting workload needs measurement before capacity can be established.'},
        ]
        request = 'Create a website server for a Python reporting portal with a European audience.'
        answers = [{'question_id': 'website_region', 'value': 'Frankfurt'}]
        result = Workflow(model=model).run(request, answers, lambda *_: None)
        pending = result['questions'][0]
        self.assertEqual('website_size', pending['id'])
        self.assertEqual('model', pending['presentation_source'])
        self.assertIn('reporting portal', pending['prompt'])
        context = model.generate.call_args.args[1]
        self.assertEqual('en', context['reply_language'])
        self.assertEqual(request, context['request'])
        self.assertEqual(answers, context['answers'])
        self.assertEqual('eu-central-1', context['evidence']['facts']['region'])
        self.assertEqual(context['pending_question']['options'], pending['options'])
        self.assertEqual('t3.medium', pending['options'][-1]['description'])
        self.assertNotIn('Next.js', str(context))
        self.assertEqual(2, model.generate.call_count)

    def test_generic_catalog_questions_also_use_contextual_wording(self):
        model = Mock()
        model.name = 'test-provider'
        model.generate.side_effect = [
            {'facts': {'s3': True, 'versioning': True}, 'unsupported': []},
            {'prompt': 'Where should the versioned archive be stored?',
             'reason': 'Select the AWS region that meets your data location requirements.'},
        ]
        result = Workflow(model=model).run('Create a private S3 archive with versioning.', [], lambda *_: None)
        self.assertEqual('model', result['questions'][0]['presentation_source'])
        self.assertIn('versioned archive', result['questions'][0]['prompt'])
        self.assertEqual('region', result['questions'][0]['id'])

    def test_failure_is_explicit_and_cannot_change_question_identity_or_options(self):
        question = {'id': 'region', 'prompt': 'Where?', 'reason': 'Choose a region.',
                    'options': [{'value': 'Tokyo', 'label': 'Tokyo'}]}
        original = copy.deepcopy(question)
        def generate(_prompt, _context, validate):
            return validate({'prompt': 'Changed', 'reason': 'Choose another option',
                             'options': [{'value': 'invented'}]})
        result = clarify(question, generate=generate, request='Plan storage.', answers=[])
        self.assertEqual({**original, 'presentation_source': 'fallback'}, result)
        self.assertEqual(original, question)
        fixture = clarify(question, request='Plan storage.', answers=[])
        self.assertEqual('fixture', fixture['presentation_source'])
        for value in [{'prompt': '', 'reason': 'x'}, {'prompt': 'x', 'reason': 'y' * 2401}]:
            with self.subTest(value=value), self.assertRaises(AgentError):
                parse(value)
