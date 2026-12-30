import shutil
import subprocess
import tempfile
import unittest

import yaml

from iac_agent.cloud_stack import Uncovered, stack, supported
from iac_agent.blueprint_contract import SERVICES
from iac_agent.cloudformation import guide
from iac_agent.hcl import load_hcl
from iac_agent.websites import static
from test_blueprint import blueprint, row
from test_blueprint_services import answers, build


def package(*rows):
    b, a = blueprint(*rows), []
    while (result := build(b, a))["status"] == "WAITING_FOR_INPUT":
        a += answers(result)
    return result["files"]


SHOP = [row("elbv2.load_balancer", "front", internal=False), row("elbv2.listener", "listen", "front", "pool"),
        row("elbv2.target_group", "pool", "one", "two", port=8080, health_check=[dict(path="/health")]),
        row("ec2.instance", "one"), row("ec2.instance", "two"), row("rds.instance", "data", engine="postgres", multi_az=True)]
WORKER = [row("ecs.cluster", "cluster"), row("logs.group", "logs"), row("ecs.task_definition", "task", "logs"),
          row("ecs.service", "worker", "cluster", "task", "queue", desired_count=2), row("sqs.queue", "queue")]


class CloudStackTests(unittest.TestCase):
    def test_shop_keeps_every_link_and_safety_setting(self):
        files = package(*SHOP)
        resources = yaml.safe_load(files["template.yaml"])["Resources"]
        kinds = {}
        for name, body in resources.items():
            kinds.setdefault(body["Type"].removeprefix("AWS::"), {})[name] = body
        database = next(iter(kinds["RDS::DBInstance"].values()))
        self.assertEqual("Snapshot", database["DeletionPolicy"])
        for key, value in dict(MultiAZ=True, StorageEncrypted=True, PubliclyAccessible=False, DeletionProtection=True,
                               ManageMasterUserPassword=True, BackupRetentionPeriod=7).items():
            self.assertEqual(value, database["Properties"][key], key)
        targets = next(iter(kinds["ElasticLoadBalancingV2::TargetGroup"].values()))["Properties"]["Targets"]
        self.assertEqual([("One", 8080), ("Two", 8080)], [(t["Id"]["Ref"], t["Port"]) for t in targets])
        # Terraform opens nothing outbound unless asked. CloudFormation would open everything.
        for group in kinds["EC2::SecurityGroup"].values():
            self.assertEqual("127.0.0.1/32", group["Properties"]["SecurityGroupEgress"][0]["CidrIp"])
        rules = [*kinds["EC2::SecurityGroupIngress"].values(), *kinds.get("EC2::SecurityGroupEgress", {}).values()]
        self.assertEqual(files["main.tf"].count('resource "aws_security_group_rule"'), len(rules))
        public = [r for r in rules if r["Type"].endswith("Ingress") and r["Properties"].get("CidrIp") == "0.0.0.0/0"]
        self.assertEqual([80], [r["Properties"]["FromPort"] for r in public])

    def test_worker_reads_only_its_queue(self):
        resources = yaml.safe_load(package(*WORKER)["template.yaml"])["Resources"]
        policy = next(r for r in resources.values() if r["Type"] == "AWS::IAM::Policy")["Properties"]["PolicyDocument"]
        self.assertEqual({"Fn::GetAtt": ["Queue", "Arn"]}, policy["Statement"][0]["Resource"])
        task = next(r for r in resources.values() if r["Type"] == "AWS::ECS::TaskDefinition")["Properties"]
        self.assertEqual({"Ref": "Queue"}, task["ContainerDefinitions"][0]["Environment"][0]["Value"])
        self.assertEqual({"Ref": "Logs"}, task["ContainerDefinitions"][0]["LogConfiguration"]["Options"]["awslogs-group"])

    def test_unknown_settings_are_refused_not_dropped(self):
        document = load_hcl(package(*SHOP)["main.tf"])
        self.assertTrue(supported(document))
        for kind, group in document["resource"].items():
            body = next(iter(group.values()))
            body["surprise"] = True
            with self.subTest(kind=kind):
                if kind not in ("aws_iam_role_policy_attachment",):
                    self.assertRaises(Uncovered, stack, document)
                    self.assertIsNone(supported(document))
            del body["surprise"]
        document["resource"]["aws_kms_key"] = {"k": {}}
        self.assertRaises(Uncovered, stack, document)

    def test_website_stays_private_behind_cloudfront(self):
        spec = dict(region="ap-southeast-1", bucket_name="shop-pages", versioning=True, default_page="home.html")
        template = static.stack(spec)
        resources = yaml.safe_load(template)["Resources"]
        self.assertEqual({True}, set(resources["Bucket"]["Properties"]["PublicAccessBlockConfiguration"].values()))
        self.assertEqual("home.html", resources["Distribution"]["Properties"]["DistributionConfig"]["DefaultRootObject"])
        grant = resources["BucketPolicy"]["Properties"]["PolicyDocument"]["Statement"]
        self.assertEqual(["s3:GetObject"], [g["Action"] for g in grant])
        self.assertIn("distribution/${Distribution}", str(grant[0]["Condition"]))
        self.assertIn("s3 sync ./site", guide(template))

    @unittest.skipUnless(shutil.which("cfn-lint"), "cfn-lint is not installed")
    def test_templates_pass_cfn_lint(self):
        designs = {"shop": SHOP, "worker": WORKER, **{kind: [row(kind, "example")] for kind in SERVICES}}
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            paths.append(f"{folder}/site.yaml")
            with open(paths[-1], "w") as file:
                file.write(static.stack(dict(region="us-east-1", bucket_name="$prefix", versioning=False, default_page="index.html")))
            for name, rows in designs.items():
                paths.append(f"{folder}/{name}.yaml")
                with open(paths[-1], "w") as file:
                    file.write(package(*rows)["template.yaml"])
            result = subprocess.run(["cfn-lint", "--non-zero-exit-code", "error", "--", *paths], capture_output=True, text=True, timeout=90)
        self.assertEqual(0, result.returncode, result.stdout)
