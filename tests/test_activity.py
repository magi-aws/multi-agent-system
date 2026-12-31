import unittest

from iac_agent import activity
from iac_agent.blueprint import build
from iac_agent.network_request import network


class ActivityTests(unittest.TestCase):
    def test_every_agent_reports_what_it_did(self):
        sent = []
        request = '2 private EC2 public ALB 2 zones in Tokyo auto scaling 2 to 5 RDS PostgreSQL multi-az'
        with activity.recording(sent.append) as record:
            result = build(network(request, [], False))
        self.assertEqual('SUCCEEDED', result['status'])
        rows = record.rows
        self.assertEqual(['Planner', 'Writer', 'Reviewer', 'Draw'], list(dict.fromkeys(r['agent'] for r in rows)))
        named = {r['name']: r for r in rows}
        self.assertEqual(dict(low=2, high=5, size='t3.micro'), named['servers']['data'])
        self.assertEqual(dict(standby=True, open=False), named['database']['data'])
        self.assertEqual(dict(zones=2), named['network']['data'])
        self.assertEqual(result['files']['main.tf'].count('resource "'), named['main.tf']['data']['resources'])
        self.assertEqual({'done'}, {r['status'] for r in rows if r['name'] != 'cfn-lint'})
        self.assertGreater(named['architecture.drawio']['data']['nodes'], 5)
        self.assertEqual(result['files']['main.tf'][:activity.MOST_SOURCE], sent[-1]['draft_source'])
        self.assertIn('running', {r['status'] for s in sent for r in s['activity']})

    def test_a_failed_step_is_shown_as_failed(self):
        with activity.recording(lambda data: None) as record:
            with self.assertRaises(ValueError):
                with activity.step('Reviewer', 'tool', 'terraform validate'):
                    raise ValueError
        self.assertEqual('failed', record.rows[0]['status'])

    def test_nothing_is_recorded_outside_a_run(self):
        with activity.step('Draw', 'tool', 'x') as seen:
            seen['nodes'] = 1
        activity.note('Draw', 'tool', 'x')
