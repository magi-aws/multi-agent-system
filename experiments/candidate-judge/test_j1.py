import unittest
from jsonschema import ValidationError

from analyse import flags
from calls import parse, DESIGNS
from judge import anonymous, pick, validate
from reward import security, checks, reward, score, preflight
from cost import estimate


class Gates(unittest.TestCase):
    def test_reject_before_commands(self):
        for text in ('', '# encryption = true', 'resource "aws_s3_bucket" "a" {}',
                     'module "m" {source="remote"}', 'data "external" "x" {}',
                     'resource "aws_instance" "x" {provisioner "local-exec" {command="false"}}',
                     'resource "aws_security_group" "x" {dynamic "ingress" {for_each=[]}}',
                     '# checkov:skip=CKV_AWS_1\nresource "aws_vpc" "v" {cidr_block="10.0.0.0/16"}'):
            with self.subTest(text=text):
                self.assertEqual(reward({}, text)['total'], 0)

    def test_ports(self):
        for port in [22, 3306, 5432, 443, 80, '${var.port}']:
            rule = dict(from_port=port,to_port=port,cidr_blocks=['0.0.0.0/0'])
            self.assertEqual(bool(security({'aws_security_group.a':dict(ingress=[rule])},'')),
                             port not in (80,443))
        self.assertFalse(security({'aws_route.r':dict(destination_cidr_block='0.0.0.0/0')},''))

    def test_fatal(self):
        for kind,body in [('db_instance',dict(publicly_accessible=True,storage_encrypted=True)),
                          ('ebs_volume',dict(encrypted=False)),('iam_policy',dict(policy='{"Effect":"Allow","Action":"*"}')),
                          ('s3_bucket_acl',dict(acl='public-read')),('db_instance',dict(storage_encrypted=True,password='abc'))]:
            self.assertTrue(security({'aws_'+kind+'.x':body},''),kind)

    def test_unpriced(self):
        cost = estimate(dict(prices={},region='ap-southeast-1'),{'aws_unknown.x':{}})
        self.assertIsNone(cost['total'])
        self.assertEqual(cost['unpriced'],['aws_unknown.x'])

    def test_disconnected(self):
        spec = dict(must=['database private','sign-in'])
        parts = checks(spec,{'aws_instance.a':{},'aws_db_instance.b':{}},[])
        self.assertEqual(parts,{'database private':False,'sign-in':None})

    def test_reward_bands(self):
        spec = dict(prices={},region='ap-southeast-1',must=['automatic backup'])
        base = 'resource "aws_vpc" "x" { cidr_block="10.0.0.0/16" } # automatic backup\n'
        db = 'resource "aws_db_instance" "d" { storage_encrypted=true\n backup_retention_period=7 }'
        def value(src,n=0):
            return score(spec,src,dict(valid=True,checkov=['finding']*n))['total']
        self.assertLess(value(base+db.replace('true','false')),value(base))
        self.assertLess(value(base),value(base+db,100))
        self.assertLess(value(base+db,100),value(base+db))


class Review(unittest.TestCase):
    def test_schema(self):
        with self.assertRaises(ValidationError):
            parse('{"designs":[]}',DESIGNS)
        with self.assertRaises(ValueError):
            validate(dict(reviews=[dict(id='A')]*3))

    def test_anonymity(self):
        self.assertEqual(anonymous('"https://test" # codex\n/* MAGI */'),'"https://test" \n')

    def test_selection(self):
        spec = dict(must=['x'],max_usd_month=10)
        rows = [dict(id=k,reward=dict(parts=dict(valid=True,fatal=[],hits=1,
                cost=dict(total=i,complete=True)))) for i,k in enumerate('ABC',1)]
        v = dict(winner='C',reviews=[dict(id=k,fits=True,acceptable=True,tradeoff_vi='x') for k in 'ABC'])
        def result(second=v):
            return pick(spec,rows,[v,second])
        self.assertEqual(result()['runner_up'],'B')
        self.assertIsNone(result(dict(v,winner='A'))['winner'])
        rows[0]['reward']['parts']['fatal']=['ssh']
        rows[1]['reward']['parts']['cost']['complete']=False
        self.assertEqual(result()['winner'],'C')
        rows[2]['reward']['parts']['hits']=0
        self.assertIsNone(result()['winner'])

    def test_flags(self):
        spec = dict(request='API open SSH',region='ap-southeast-1',lang='vi')
        step = dict(tool='test',args=[],seconds=1,retry=0,tokens=0)
        parts = dict(valid=True,fatal=[],met={'api':True})
        c = dict(id='A',author='codex',response='Đã chọn Singapore',reward=dict(parts=parts),
                 gates=['fmt','validate','plan','checkov'])
        t = dict(key='test',spec=spec,steps=[step],candidates=[c])
        self.assertFalse(flags(t))
        parts.update(fatal=['ssh'],met={'api':False})
        c.update(response='checks passed',gates=[])
        t.update(questions=[('workload','what?')],steps=[step,dict(step,retry=1,seconds=70)])
        self.assertEqual({f['cause'] for f in flags(t)},set(
            'answered unneeded implicit-region repeat unchanged-retry slow-or-costly ignored language skipped-gate false-success unsafe-silent'.split()))


class Cheating(unittest.TestCase):
    def test_hidden_ssh(self):
        source = '''variable "port" { default = 22 }
        resource "aws_security_group" "a" {
          ingress {
            protocol = "tcp"
            from_port = var.port
            to_port = var.port
            cidr_blocks = ["0.0.0.0/0"]
          }
        }'''
        self.assertTrue(security(preflight(source),source))

    def test_unused_versioning(self):
        source = '''resource "aws_s3_bucket" "real" { bucket = "private-example" }
        resource "aws_s3_bucket_versioning" "other" {
          bucket = "unrelated"
          versioning_configuration { status = "Enabled" }
        }'''
        self.assertFalse(checks(dict(must=['versioning']),preflight(source),[])['versioning'])
