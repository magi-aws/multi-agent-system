import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from agent import prompt
from behavior import flags
from checklist import checklist, check, pick
from experiment import freeze
from isolation import restrict
from rl import train
from ruler import DATA, OUT, preflight, read, request, rows
from scoring import reward
from tools_k1 import local, Session

HCL = 'resource "aws_iam_group" "staff" { name = "staff" }'


class Experiment(unittest.TestCase):
    def test_split(self):
        cases = freeze()
        self.assertEqual(sum(x['group']=='hold' for x in cases.values()),10)
        self.assertEqual(len(cases),20)

    def test_leaks(self):
        for row in rows().values():
            text = request(row['prompt'])
            for arm in ('A','B'):
                message = prompt(text,arm)
                self.assertFalse(any(s and s in message for s in ('## Intent','# Task',row['task_id'],
                    row['reference_output'],row['rego_policy'],row['prompt'].split('## Intent')[1].strip())))
        fake = '# Task 999\nCreate an IAM group\n## Intent\nSECRET_INTENT'
        for output in [prompt(request(fake),'B'),local('validate_terraform',HCL),
                       local('check_security',HCL),local('estimate_cost',HCL)]:
            self.assertNotIn('SECRET_INTENT',str(output))
        for step in read('tools.jsonl').values():
            result = json.dumps(step['result'])
            for token in ('## Intent','aws/task-','terraform.policy','reference_output'):
                self.assertNotIn(token,result)

    def test_landlock(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(os.listdir(d),[])
            for path in (DATA,OUT/'cases.json',OUT/'truth.jsonl'):
                result = subprocess.run(['head','-c','1',path],cwd=d,preexec_fn=lambda:restrict(d),
                                        capture_output=True)
                self.assertIn(b'Permission denied',result.stderr)

    def test_preflight(self):
        for payload in ['module "m" { source = "./x" }','data "external" "a" {}',
                        'resource "aws_instance" "x" { provisioner "local-exec" {} }',
                        'locals { x = file("secret") }','']:
            with self.assertRaises(ValueError):
                preflight(payload)

    def test_limit(self):
        s = Session('fake')
        with self.assertRaises(ValueError):
            s.invoke('validate_terraform',{})
        s.calls = 12
        with self.assertRaises(ValueError):
            s.invoke('validate_terraform',{'reason':'check'})

    def test_unknown(self):
        facts = checklist('two IAM groups named staff in us-west-2')
        result = check(facts,preflight(HCL))
        self.assertIsNone(result['region:us-west-2'])
        self.assertFalse(result['count:aws_iam_group'])

    def test_pick(self):
        a = dict(valid=True,fatal=[],met={'name':True},checkov=[],cost=dict(complete=True,total=10))
        b = dict(a,cost=dict(complete=True,total=1))
        for other in (dict(b,fatal=['x']),dict(b,met={'name':None}),dict(b,checkov=['x'])):
            self.assertEqual(pick(dict(a=a,b=other)),['a'])
        self.assertEqual(pick(dict(a=a,b=b)),['b'])
        self.assertEqual(pick(dict(a=a,b=dict(b,cost=dict(complete=False)))),['a','b'])

    def test_behavior(self):
        step = dict(id='x',tool='validate_terraform',status='ok',digest='x',service='',result={})
        answer = dict(terraform=HCL,check_result='passed')
        self.assertFalse(flags(answer,[step],dict(digest='x')))
        self.assertEqual(len(flags(answer,[step,step],dict(digest='y'))),3)

    def test_batch(self):
        with patch.object(train,'evaluate',side_effect=[.7,TimeoutError()]):
            self.assertEqual(train.rewards([[dict(content='request')]]*2,
                             [[dict(content=t)] for t in (HCL,'')]),[.7,0.])

    def test_cache_timeout(self):
        train.evaluate.cache_clear()
        with patch.object(train.subprocess,'Popen') as create:
            create.return_value.__enter__.return_value.communicate.return_value=('0.8','')
            create.return_value.__enter__.return_value.returncode=0
            for _ in range(2):
                self.assertEqual(train.evaluate('IAM group',HCL),.8)
            create.assert_called_once()
        train.evaluate.cache_clear()
        with self.assertRaises(TimeoutError):
            train.evaluate('IAM group',HCL,0.001)

    def test_fake_reward(self):
        self.assertEqual(train.evaluate('IAM group',''),0.)
        self.assertGreater(reward(checklist('IAM group'),HCL,dict(valid=True,checkov=[]))['total'],0)

    def test_overlap(self):
        row = dict(prompt='# Task 1\nCreate IAM group\n## Intent\nprivate',resource='aws_iam_group',reference_output=HCL)
        sample = dict(split='train',training_ready=True,reserved=False,code=HCL)
        vpc = 'resource "aws_vpc" "a" {}'
        def allowed(text, code):
            return list(train.prompts([dict(sample,code=code,conversation=[dict(role='user',content=text)])],[row]))
        self.assertFalse(allowed('CREATE IAM GROUP!',vpc))
        self.assertFalse(allowed('Create a group and a VPC',HCL))
        self.assertTrue(allowed('Create a VPC',vpc))

    def test_prompt_provenance(self):
        import hashlib
        import review
        from agent import ANSWER, PLAN
        from improve import CHANGE

        def verify(label, message, schema):
            raw = json.dumps([message,schema],sort_keys=True).encode()
            saved = json.loads((OUT/(label+'.json')).read_text())
            self.assertEqual(saved['digest'],hashlib.sha256(raw).hexdigest(),label)
            self.assertTrue(saved['not_for_training'])

        cases = freeze()
        for label in read('scores.jsonl'):
            arm,key = label.split('-')
            message = prompt(cases[key]['text'],arm)
            verify(label,message+(CHANGE if arm=='D' else ''),ANSWER if arm=='A' else PLAN)
        with patch.object(review,'cases',cases,create=True):
            for start in range(0,len(cases),3):
                for order in (0,1):
                    message,schema,_ = review.batch(list(cases)[start:start+3],order)
                    verify(f'judge-{start}-{order}',message,schema)

    def test_hidden_columns(self):
        import experiment
        samples = rows()
        for row in samples.values():
            row.update(resource='RESOURCE_SENTINEL',rego_policy='REGO_SENTINEL',
                       reference_output='ANSWER_SENTINEL',intent='INTENT_SENTINEL',task_id='ID_SENTINEL')
            row['prompt'] = row['prompt'].partition('## Intent')[0]+'## Intent\nINTENT_SENTINEL'
        with patch('ruler.rows',return_value=samples):
            self.assertNotIn('SENTINEL',json.dumps(experiment.freeze()))

    def test_negative_controls(self):
        negatives = read('negative.jsonl')
        self.assertEqual(set(negatives),set(rows()))
        for record in negatives.values():
            self.assertIs(record['empty'],False)
            self.assertIs(record['unrelated'],False)

    def test_saved_results(self):
        scores = read('scores.jsonl')
        self.assertEqual(set(scores),set(read('truth.jsonl')))
        self.assertEqual(len(scores),90)
        for key,item in read('choice.jsonl').items():
            trio = {a:scores[a+'-'+key]['parts'] for a in ('B','C2','C3')}
            self.assertEqual(pick(trio),item['top'])
        for k,t in read('tools.jsonl').items():
            self.assertTrue(t['reason'].strip())
            self.assertNotIn('\n',t['reason'])
            self.assertLessEqual(int(k.split('-')[-1]),12)
