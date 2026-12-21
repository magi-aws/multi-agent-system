import copy
import unittest

from cfn_adoption import make, lint_command
import subprocess


class CfnAdoptionTest(unittest.TestCase):
    def test_wheel_console_entrypoint(self):
        command = lint_command()
        self.assertIn("-I", command)
        self.assertEqual(subprocess.check_output([*command, "--version"], text=True).strip(), "cfn-lint 1.64.0")

    def test_visible_adoption_preserves_observed_and_desired_separately(self):
        code = 'Resources:\n  Bucket:\n    Type: AWS::S3::Bucket\n'
        seed = {'id': 'cfn-example', 'source_format': 'cloudformation', 'files': {'main.yaml': code}}
        observed = [{'id': 'Bucket', 'type': 's3.bucket', 'operation': 'reference',
                     'properties': {}, 'depends_on': []}]
        context = {'template_context': {'Parameters': {'Suffix': {'Type': 'String', 'Default': 'keep'}}},
                   'resource_context': {'Bucket': {'DeletionPolicy': 'Retain'}}}
        original = copy.deepcopy((seed, observed, context))
        for language in ['en', 'vi']:
            row = make(seed, observed, context, language)
            self.assertEqual(row['student']['files'], {'main.yaml': code})
            self.assertEqual(row['files'], row['student']['files'])
            self.assertEqual(row['gold']['resources'][0]['operation'], 'create')
            self.assertEqual(row['gold']['observed_resources'][0]['operation'], 'reference')
            self.assertEqual(row['gold']['constraints']['resource_context'], context['resource_context'])
            self.assertEqual(row['plan']['bindings']['parameters']['Suffix']['Default'], 'keep')
            self.assertIn({'path': '/resources', 'source': 'turn:0',
                'quote': row['student']['conversation'][0]['content']}, row['gold']['evidence'])
            self.assertFalse(row['training_ready'])
            self.assertEqual(row['origin'], 'synthetic_code_only_baseline_adoption')
            self.assertEqual(row['lineage_group'], 'source:cfn-example')
        self.assertEqual((seed, observed, context), original)


if __name__ == '__main__':
    unittest.main()
