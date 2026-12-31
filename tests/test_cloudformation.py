"""Cross-check the two published formats independently of their serializers."""

import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

import yaml

from iac_agent.api import _download
from iac_agent.contracts import RequestError
from iac_agent.cloudformation import guide, render
from iac_agent.hcl import load_hcl
from iac_agent.terraform import bindings_for, render as terraform, sha256
from iac_agent.websites.terraform import render as website
from iac_agent.workflow import Workflow


class CloudFormationTests(unittest.TestCase):
    def parity(self, source, template):
        doc = load_hcl(source)
        tf = doc["resource"]
        stack = yaml.safe_load(template)
        self.assertIn(doc["provider"]["aws"]["region"], stack["Description"])
        resources = stack["Resources"]
        props = {key: item["Properties"] for key, item in resources.items()}
        expected = {}
        if "aws_s3_bucket" in tf:
            expected["Bucket"] = "S3::Bucket"
            bucket = props["Bucket"]
            name = tf["aws_s3_bucket"]["app"].get("bucket")
            self.assertEqual(bucket.get("BucketName"), {"Ref": "BucketName"} if name == "${var.bucket_name}" else name)
            self.assertEqual(bucket.get("VersioningConfiguration", {}).get("Status"),
                             "Enabled" if "aws_s3_bucket_versioning" in tf else None)
            flags = tf["aws_s3_bucket_public_access_block"]["app"]
            self.assertEqual(bucket["PublicAccessBlockConfiguration"],
                             {key.title().replace("_", ""): v for key, v in flags.items() if key != "bucket"})
            rule = tf["aws_s3_bucket_server_side_encryption_configuration"]["app"]["rule"]
            encryption = bucket["BucketEncryption"]["ServerSideEncryptionConfiguration"][0]
            self.assertEqual(encryption["ServerSideEncryptionByDefault"]["SSEAlgorithm"],
                             rule["apply_server_side_encryption_by_default"]["sse_algorithm"])
        if "aws_vpc" in tf:
            expected.update(Vpc="EC2::VPC", Routes="EC2::RouteTable")
            vpc = tf["aws_vpc"]["app"]
            self.assertEqual(props["Vpc"], dict(CidrBlock=vpc["cidr_block"], EnableDnsSupport=vpc["enable_dns_support"],
                                                EnableDnsHostnames=vpc.get("enable_dns_hostnames", False)))
            self.assertEqual(props["Routes"], {"VpcId": {"Ref": "Vpc"}})
            for i, (key, subnet) in enumerate(tf.get("aws_subnet", {}).items(), 1):
                expected[f"Subnet{i}"] = "EC2::Subnet"
                expected[f"Association{i}"] = "EC2::SubnetRouteTableAssociation"
                self.assertEqual(props[f"Subnet{i}"], dict(VpcId={"Ref": "Vpc"}, CidrBlock=subnet["cidr_block"],
                    MapPublicIpOnLaunch=subnet["map_public_ip_on_launch"],
                    AssignIpv6AddressOnCreation=subnet["assign_ipv6_address_on_creation"]))
                self.assertEqual(props[f"Association{i}"], dict(SubnetId={"Ref": f"Subnet{i}"}, RouteTableId={"Ref": "Routes"}))
                self.assertEqual(tf["aws_route_table_association"][key]["subnet_id"], "${aws_subnet." + key + ".id}")
        if "aws_instance" in tf:
            expected.update(Server="EC2::Instance", SecurityGroup="EC2::SecurityGroup")
            server, instance = props["Server"], tf["aws_instance"]["app"]
            self.assertEqual(server["InstanceType"], instance["instance_type"])
            self.assertEqual(server["MetadataOptions"], {k.title().replace("_", ""): v for k, v in instance["metadata_options"].items()})
            self.assertEqual(server["BlockDeviceMappings"][0]["Ebs"],
                             {k.title().replace("_", ""): v for k, v in instance["root_block_device"].items()})
            network, = server["NetworkInterfaces"]
            self.assertEqual(network["AssociatePublicIpAddress"], instance["associate_public_ip_address"])
            subnet_key = instance["subnet_id"].split(".")[1]
            self.assertEqual(props[network["SubnetId"]["Ref"]]["CidrBlock"], tf["aws_subnet"][subnet_key]["cidr_block"])
            self.assertEqual(network["GroupSet"], [{"Fn::GetAtt": ["SecurityGroup", "GroupId"]}])
            group = props["SecurityGroup"]
            self.assertEqual(group["VpcId"], {"Ref": "Vpc"})
            for direction in ("Ingress", "Egress"):
                rules = tf["aws_security_group"]["app"][direction.lower()]
                actual = group["SecurityGroup" + direction]
                if direction == "Egress" and not rules:
                    self.assertEqual([rule["CidrIp"] for rule in actual], ["127.0.0.1/32"])
                else:
                    self.assertEqual(actual, [dict(IpProtocol=r["protocol"], CidrIp=r["cidr_blocks"][0],
                        FromPort=r["from_port"], ToPort=r["to_port"], Description=r["description"]) for r in rules])
            if "aws_route" in tf:
                expected.update(Gateway="EC2::InternetGateway", Internet="EC2::Route", Attachment="EC2::VPCGatewayAttachment",
                                Role="IAM::Role", Profile="IAM::InstanceProfile")
                self.assertEqual(props["Attachment"], dict(InternetGatewayId={"Ref": "Gateway"}, VpcId={"Ref": "Vpc"}))
                self.assertEqual(props["Internet"], dict(GatewayId={"Ref": "Gateway"}, RouteTableId={"Ref": "Routes"},
                    DestinationCidrBlock=tf["aws_route"]["internet"]["destination_cidr_block"]))
                self.assertEqual(props["Role"]["ManagedPolicyArns"], [tf["aws_iam_role_policy_attachment"]["ssm"]["policy_arn"]])
                self.assertEqual(props["Role"]["AssumeRolePolicyDocument"], json.loads(tf["aws_iam_role"]["server"]["assume_role_policy"]))
                self.assertEqual(props["Profile"]["Roles"], [{"Ref": "Role"}])
                self.assertEqual(server["IamInstanceProfile"], {"Ref": "Profile"})
                self.assertEqual(server["UserData"]["Fn::Base64"], instance["user_data"])
                self.assertEqual(stack["Parameters"]["Image"]["Default"], doc["data"]["aws_ssm_parameter"]["al2023"]["name"])
                self.assertEqual(server["ImageId"], {"Ref": "Image"})
            else:
                self.assertEqual(server["ImageId"], {"Ref": "Image"} if instance["ami"] == "${var.ami_id}" else instance["ami"])
        self.assertEqual({key: item["Type"] for key, item in resources.items()},
                         {key: "AWS::" + value for key, value in expected.items()})

    @patch("iac_agent.cloudformation.subprocess.run", side_effect=FileNotFoundError)
    def test_regression_shapes_and_missing_validator(self, _run):
        cases = json.loads((Path(__file__).parents[1] / "eval/system-1000.json").read_text())
        seen = set()
        for i, case in enumerate(cases):
            if case["task"] != "generate":
                continue
            shape = tuple(case["expected"]["resource_types"])
            if shape in seen and i % 17:
                continue
            if case['category'] == 'static-site':
                files = Workflow().run(case['prompt'], case['answers'], lambda *_: None)['files']
                kinds = {r['Type'] for r in yaml.safe_load(files['template.yaml'])['Resources'].values()}
                self.assertEqual({'AWS::S3::Bucket', 'AWS::S3::BucketPolicy', 'AWS::CloudFront::Distribution',
                                  'AWS::CloudFront::OriginAccessControl'}, kinds)
                continue
            seen.add(shape)
            with self.subTest(case=case["id"]):
                files = Workflow().run(case["prompt"], case["answers"], lambda *_: None)["files"]
                self.parity(files["main.tf"], files["template.yaml"])
                self.assertEqual(json.loads(files["cfn-lint.json"])["status"], "not validated")
                self.assertEqual(json.loads(files["manifest.json"])["artifacts"]["template.yaml"]["sha256"],
                                 sha256(files["template.yaml"]))
        self.assertEqual(len(seen), 6)

    def test_download_rejects_mismatched_template(self):
        run = Workflow().run("Create a private S3 bucket in Tokyo.", [], lambda *_: None)
        run["files"]["template.yaml"] += "# modified"
        for path in ("template.yaml", "cloudformation.zip", "cfn-lint.json"):
            with self.assertRaises(RequestError) as error:
                _download(run, path)
            self.assertEqual(error.exception.status, 409)

    def test_edits_and_subnet_selection(self):
        spec = dict(vpc=True, ec2=True, s3=True, bucket_name="demo-private-name", versioning=True,
                    region="ap-southeast-1", vpc_cidr="10.0.0.0/16", instance_type="t3.small",
                    subnet_cidrs=[f"10.0.{i}.0/24" for i in range(4)], ec2_subnet_index=2,
                    ami="ami-12345678", tcp_port=443, tcp_source="192.0.2.0/24")
        for changes in ({}, dict(s3=False), dict(ec2=False, s3=True), dict(subnet_cidrs=[])):
            spec.update(changes)
            source = terraform(bindings_for(spec), spec)
            self.parity(source, render(load_hcl(source)))

    def test_website_profiles(self):
        for delivery in ("prepare", "container"):
            source = website(dict(instance_type="t3.small", region="ap-southeast-1", delivery=delivery,
                                  image="nginx:stable", port=8080, disk_size=40, http_source="192.0.2.0/24"))
            self.parity(source, render(load_hcl(source)))

    def test_package_explains_how_to_run_it(self):
        run = Workflow().run("Create a private S3 bucket in Tokyo.", [], lambda *_: None)
        with zipfile.ZipFile(io.BytesIO(_download(run, "cloudformation.zip").body)) as archive:
            self.assertEqual({"template.yaml", "cfn-lint.json", "README.md", "manifest.json"}, set(archive.namelist()))
            text = archive.read("README.md").decode()
        self.assertIn("--region ap-northeast-1", text)
        self.assertNotIn("CAPABILITY_IAM", text)
        self.assertNotIn("--parameters", text)
        website_text = guide(render(load_hcl(website(dict(instance_type="t3.small", region="eu-central-1", delivery="prepare")))))
        self.assertIn("--region eu-central-1", website_text)
        self.assertIn("--capabilities CAPABILITY_IAM", website_text)
        self.assertNotIn("--parameters", website_text)
        spec = dict(vpc=True, ec2=True, s3=False, bucket_name=None, versioning=False, region="ap-southeast-1",
                    vpc_cidr="10.0.0.0/16", instance_type="t3.small", subnet_cidrs=["10.0.1.0/24"],
                    ec2_subnet_index=0, ami="variable")
        server_text = guide(render(load_hcl(terraform(bindings_for(spec), spec))))
        for name in ("Image", "RootDevice"):
            self.assertIn(f"ParameterKey={name},ParameterValue=...", server_text)
