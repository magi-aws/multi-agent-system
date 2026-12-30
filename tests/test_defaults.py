"""Recommended answers use the same catalog and rendering as explicit picks."""

import json
import unittest

from iac_agent.choices import options, resolve_answer
from iac_agent.workflow import Workflow


class DefaultsTests(unittest.TestCase):
    def test_commands_are_whole_answers_only(self):
        question = {'id': 'region', 'options': options('region', True, {})}
        for text in ('không biết', 'sao cũng được', 'tuỳ bạn', 'khong ro', 'you decide',
                     'default', 'Chọn giúp mình', 'Choose for me'):
            self.assertEqual({'value': 'Singapore', 'question_id': 'region', 'default': True, 'rest': False},
                             resolve_answer(question, text))
        self.assertTrue(resolve_answer(question, 'Dùng mặc định cho phần còn lại')['rest'])
        self.assertNotIn('default', resolve_answer(question, 'default? use Tokyo'))
        for topic in ('website_port', 'website_image', 'public_ip_conflict', 'website_scope'):
            self.assertIsNone(resolve_answer({'id': topic, 'options': options(topic, False, {})}, 'default'))

    def test_everyday_delegation_phrases(self):
        question = {'id': 'region', 'options': options('region', True, {})}
        for text in ('ko biet', 'k biết nữa', 'khong ro nua, ban chon di', 'cái nào cũng được', 'mình không rành, chọn giúp',
                     'thôi bạn chọn đại đi', 'tuỳ', 'up to you', "I don't know"):
            with self.subTest(text=text):
                self.assertTrue(resolve_answer(question, text).get('default'))
        for text in ('không biết Tokyo có rẻ hơn không?', 'không dùng mặc định', 'chọn Tokyo', 'không biết gì về AWS',
                     'bạn chọn Tokyo đi', 'not sure if Tokyo is cheaper'):
            with self.subTest(text=text):
                self.assertNotIn('default', resolve_answer(question, text))

    def test_catalog_defaults_preserve_explicit_inputs_and_terraform(self):
        for request in ('Create EC2', 'Tạo S3', 'Create a VPC', 'Create a website server',
                        'mình muốn làm web giới thiệu công ty ở Tokyo t3.small'):
            with self.subTest(request=request):
                answers = []
                for _ in range(6):
                    result = Workflow().run(request, answers, lambda *_: None)
                    if result['status'] == 'SUCCEEDED':
                        break
                    question = result['questions'][0]
                    self.assertFalse(any(o.get('recommended') for o in question['options']))
                    self.assertEqual(1, sum(bool(o.get('fallback')) for o in question['options']))
                    self.assertTrue(all(o.get('description') for o in question['options']))
                    answers.append(resolve_answer(question, 'default'))
                self.assertEqual('SUCCEEDED', result['status'])
                explicit = [{'question_id': a['question_id'], 'value': a['value']} for a in answers]
                chosen = Workflow().run(request, explicit, lambda *_: None)
                self.assertEqual(chosen['files']['main.tf'], result['files']['main.tf'])
                requirements = json.loads(result['files']['requirements.json'])
                self.assertFalse(set(requirements['facts']) & {a['field'] for a in requirements['assumptions']})
                if 'Tokyo' in request:
                    self.assertEqual('ap-northeast-1', requirements['facts']['region'])
                    self.assertEqual('t3.small', requirements['spec']['instance_type'])

    def test_subnet_options_use_only_actual_networks(self):
        ranges = ['10.0.0.0/24', '10.0.1.0/24']
        cards = options('ec2_subnet', True, {'subnet_cidrs': ranges})
        self.assertEqual(ranges, [o['value'] for o in cards])
        self.assertEqual([True, False], [bool(o.get('fallback')) for o in cards])

    def test_private_site_cannot_default_to_public_http(self):
        pending = Workflow().run('Create a private website server', [], lambda *_: None)['questions'][0]
        self.assertEqual('website_access', pending['id'])
        self.assertIsNone(resolve_answer(pending, 'Use defaults for the rest'))
