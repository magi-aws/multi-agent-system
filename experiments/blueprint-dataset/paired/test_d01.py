from copy import deepcopy
import unittest
from expansion import bp, inspect_cfn, scoped_change, views, adapter, TASKS, sha
from d01_integrate import validate_log
from d01_static import approve

TF = """terraform {
 required_providers {
  aws = {source = "hashicorp/aws", version = "= 6.36.0"}
 }
}
provider "aws" { region = "us-west-2" }
variable "name" {type = string}
output "label" { value = var.name }
"""
CFN = """Parameters:
  Label: {Type: String}
Resources:
  Role:
    Type: AWS::IAM::Role
    Metadata: {Annotation: test}
    Properties:
      RoleName: !Ref Label
  Job:
    Type: AWS::Lambda::Function
    DependsOn: Role
    DeletionPolicy: Retain
    Properties:
      Role: !GetAtt Role.Arn
      Description: !Ref Role
Outputs:
  JobName: {Value: !Ref Job}
"""


class Contracts(unittest.TestCase):
    def test_context(self):
        obs, ctx = inspect_cfn(CFN)
        self.assertEqual(ctx["resource_context"]["Job"]["DeletionPolicy"], "Retain")
        self.assertEqual(
            ctx["resource_context"]["Role"]["Metadata"], {"Annotation": "test"}
        )
        self.assertEqual(
            ctx["template_context"]["Outputs"]["JobName"]["Value"], {"Ref": "Job"}
        )
        self.assertEqual(
            obs[0]["properties"]["name"], {"parameter": "Label", "type": "String"}
        )
        self.assertEqual(
            obs[1]["properties"]["role"], {"resource": "Role", "attribute": "Arn"}
        )
        self.assertEqual(obs[1]["properties"]["description"]["attribute"], "Ref")
        self.assertEqual(obs[1]["depends_on"], ["Role"])
        with self.assertRaises(ValueError):
            inspect_cfn(CFN.replace("!Ref Label", "!Ref Missing"))
        with self.assertRaises(ValueError):
            inspect_cfn(CFN.replace("AWS::IAM::Role", "AWS::EC2::RouteTable"))

    def test_scope_catches_non_resource_drift(self):
        old = bp.read_hcl(TF)
        new = bp.read_hcl(TF.replace("us-west-2", "us-east-2"))
        allowed = {"/provider/0/aws/region": ["us-west-2", "us-east-2"]}
        self.assertEqual(len(scoped_change(old, new, allowed)), 1)
        for changed in [
            TF.replace("var.name", '"other"'),
            TF.replace("string", "number"),
            TF + 'terraform {backend "s3" {bucket = "external"}}',
        ]:
            with self.assertRaises(ValueError):
                scoped_change(
                    old, bp.read_hcl(changed.replace("us-west-2", "us-east-2")), allowed
                )

    def test_no_implicit_providers(self):
        self.assertFalse(approve(TF))
        for other in (
            TF.replace("6.36.0", "6.37.0"),
            TF + 'module "m" {source="example"}',
            TF
            + 'resource "aws_instance" "x" { provisioner "local-exec" {command="false"} }',
            TF + 'data "external" "x" {}',
        ):
            with self.assertRaises((ValueError, AssertionError)):
                approve(other)

    def test_view_boundaries(self):
        st = dict(
            conversation=[dict(role="user", source_id="turn:0", content="Create VPC")],
            file_sources=[],
            files={},
        )
        g = bp.empty_blueprint()
        g.update(
            intent="create",
            output_format="terraform",
            resources=[
                dict(
                    type="ec2.vpc",
                    id="v",
                    properties={},
                    operation="create",
                    depends_on=[],
                )
            ],
            evidence=[dict(path="/intent", source="turn:0", quote="Create")],
            ready=True,
        )
        row = dict(id="id", student=st, gold=g)
        self.assertEqual(list(views(row)), TASKS[:1])
        g.update(
            ready=False,
            questions=[dict(path="/region", question="Region?", blocking=True)],
        )
        v = views(row)
        self.assertEqual(v[TASKS[1]]["input"], st)
        self.assertEqual(v[TASKS[2]]["target"]["files"], {})
        self.assertNotIn("engine_support", g)
        self.assertEqual(adapter(g)["engine_support"], "UNVERIFIED")
        with self.assertRaises(AssertionError):
            views(dict(row, files={"main.tf": "unexpected"}))
        st["conversation"][0]["role"] = "assistant"
        with self.assertRaises(ValueError):
            views(row)

    def test_log_tamper(self):
        cmds = [
            ["fmt", "-check"],
            ["init", "-input=false", "-backend=false", "-plugin-dir=/tmp/mirror"],
            ["validate", "-json"],
        ]
        proof = {"status": "PASS", "commands": []}
        for cmd in cmds:
            out = '{"valid":true}' if cmd[0] == "validate" else ""
            proof["commands"].append(
                dict(
                    command=["terraform", *cmd],
                    exit=0,
                    output=out,
                    stdout_sha256=sha(out.encode()),
                    stderr_sha256=sha(b""),
                )
            )
        validate_log(proof)
        for key, value in [
            ("exit", 1),
            ("stdout_sha256", "stale"),
            ("command", ["terraform", "plan"]),
        ]:
            bad = deepcopy(proof)
            bad["commands"][1][key] = value
            with self.assertRaises(AssertionError):
                validate_log(bad)
