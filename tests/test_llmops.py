import json
import unittest

from iac_agent.diagram_rules import layout
from iac_agent.llmops import review
from iac_agent.workflow import Workflow


class LLMOpsTests(unittest.TestCase):
    def package(self, choice):
        result = Workflow().run('LLMOps ' + choice + ' us-east-1', [], lambda *args: None)
        self.assertEqual(result['status'], 'SUCCEEDED')
        files = result['files']
        self.assertFalse(layout(files['architecture.drawio']))
        self.assertNotIn("aws_iam_role.", files["architecture.drawio"])
        resources = review(files['main.tf'], choice == 'fine_tune')['resource']
        self.assertEqual(resources['aws_scheduler_schedule']['daily']['state'], 'DISABLED')
        self.assertFalse(any('endpoint' in name or name.endswith('_job') or name == 'aws_lambda_invocation'
                             for name in resources))
        self.assertIn('depends on usage', files['monthly-cost.json'])
        for role in resources['aws_iam_role_policy'].values():
            for grant in json.loads(role['policy'])['Statement']:
                self.assertNotIn('*', ''.join(grant['Action']))
                if grant['Resource'] == '*':
                    self.assertIn(grant['Action'], [['ecr:GetAuthorizationToken'], ['bedrock:CreateModelImportJob']])
        return resources, files

    def test_ready(self):
        resources, files = self.package('ready')
        self.assertIn('PLACEHOLDER', files['handler.py'])
        grants = json.loads(resources['aws_iam_role_policy']['function']['policy'])['Statement']
        self.assertEqual([g['Resource'] for g in grants if 'bedrock:InvokeModel' in g['Action']],
                         ['${data.aws_bedrock_foundation_model.ready.model_arn}'])

    def test_fine_tune(self):
        resources, files = self.package('fine_tune')
        steps = json.loads(resources['aws_sagemaker_pipeline']['training']['pipeline_definition'])['Steps']
        self.assertEqual([s['Name'] for s in steps], ['Processing', 'Training', 'Evaluation', 'Register'])
        self.assertEqual(steps[-1]['Arguments']['ModelApprovalStatus'], 'PendingManualApproval')
        event = json.loads(resources['aws_cloudwatch_event_rule']['approved']['event_pattern'])
        self.assertEqual(event['detail']['ModelApprovalStatus'], ['Approved'])
        lines = [(e['access'] or {}).get('role', '').removeprefix('aws_iam_role.')
                 for e in json.loads(files['graph.json'])['edges'] if 'cell' in e]
        self.assertEqual(lines, ['timer', 'pipeline', 'pipeline', 'pipeline', '', '', 'function', 'function'])
        for name in ['train.py', 'processing.py', 'evaluation.py']:
            self.assertIn('PLACEHOLDER', files[name])
