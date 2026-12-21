from copy import deepcopy
import unittest
from cfn_adoption import make
from expansion import inspect_cfn,adapter,views
from g02_batch import repair_adoption,validate_response,proof_context

class AdoptionRevision(unittest.TestCase):
    def pair(self):
        text="""Parameters:
  Env: {Type: String, Default: demo}
Conditions:
  Active: !Equals [!Ref Env, demo]
Resources:
  Logs:
    Type: AWS::Logs::LogGroup
    Condition: Active
    DeletionPolicy: Retain
    Properties:
      LogGroupName: !Ref Env
Outputs:
  Group: {Value: !Ref Logs, Condition: Active}
"""
        seed=dict(id='cfn-test',source_format='cloudformation',files={'adopt.yaml':text})
        pair=[]
        for lang in ('en','vi'):
            row=make(seed,*inspect_cfn(text),lang)
            row.update(revision=1,views=views(row),catalog=adapter(row['gold']))
            saved=deepcopy(row)
            new=repair_adoption(row,'Check naming collisions')
            self.assertEqual(row,saved)
            self.assertEqual(new['files'],saved['files'])
            validate_response(new)
            pair.append(new)
        return pair

    def test_adoption_context(self):
        row=self.pair()[0]
        self.assertEqual(row['catalog']['projection']['constraints']['response_contract']['notation'],'YAML')
        row['gold']['constraints']['template_context']['Parameters']['Env']['Default']='new'
        with self.assertRaises(AssertionError):validate_response(row)

    def test_policy_and_logical_id(self):
        row=self.pair()[1]
        row['gold']['constraints']['resource_context']['Logs']['DeletionPolicy']='Delete'
        with self.assertRaises(AssertionError):validate_response(row)
        row=self.pair()[1]
        row['gold']['resources'][0]['id']='Changed'
        with self.assertRaises(AssertionError):validate_response(row)

    def test_bind_both_languages(self):
        pair=self.pair()
        initial=proof_context(pair,{})
        pair[1]['student']['conversation'][0]['content']='changed'
        self.assertNotEqual(initial,proof_context(pair,{}))
        pair[0]['plan']['checks']=[]
        with self.assertRaises(AssertionError):proof_context(pair,{})

class EvidenceBinding(unittest.TestCase):
    def test_edited_plan_or_output_breaks_proof(self):
        from g02_batch import verify_log, digest, sha, cfn
        pair=AdoptionRevision().pair()
        ctx=proof_context(pair,{})
        proof=dict(context=ctx,context_sha256=digest(ctx),command=[*cfn.lint_command(),'--format','json','adopt.yaml'],
                   stdout='[]',stderr='',stdout_sha256=sha(b'[]'),stderr_sha256=sha(b''),exit=0,status='PASS')
        verify_log(proof,pair,{})
        for key,value in [('stdout','[1]'),('exit',1),('command',['cfn-lint','other.yaml'])]:
            with self.assertRaises(AssertionError):
                verify_log(dict(proof,**{key:value}),pair,{})
        for row in pair:row['plan']['checks']=[]
        with self.assertRaises(AssertionError):verify_log(proof,pair,{})

    def test_descendants_inherit_exclusions(self):
        from g02_holds import hold
        h=hold('example',dict(disposition='exclude_template_and_descendants',observation='same template'),dict(evidence='matched'))
        self.assertFalse(h['eligible'])
        self.assertEqual(h['disposition'],'exclude_template_and_descendants')
