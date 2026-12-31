"""End-to-end checks using local blueprint objects and parsed, published Terraform."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

from iac_agent.blueprint import build
from iac_agent.blueprint_contract import PROPERTIES, SERVICES, VERSION, validate_blueprint
from iac_agent.blueprint_review import compare
from iac_agent.choices import resolve_answer
from iac_agent.costs.service import MonthlyCostService
from iac_agent.coverage import explain
from iac_agent.hcl import load_hcl
from iac_agent.providers import AgentError
from iac_agent.service import RequestError, RunService, RunStore
from iac_agent.terraform import PUBLIC_ACCESS_FLAGS, ref, sha256
from iac_agent.workflow import Workflow


def row(kind, identifier, *deps, **props):
    return dict(id=identifier, type=kind, operation="create", depends_on=list(deps), properties=props)


def blueprint(*rows, **overrides):
    return dict(version=VERSION, intent="create", cloud="aws", output_format="terraform",
                region="us-east-1", resources=list(rows), observed_resources=[], constraints={}, evidence=[],
                questions=[], conflicts=[], proposals=[], ready=True) | overrides


def quoted(label, text):
    """Give a blueprint the evidence a model has to supply."""
    paths = []
    for i, item in enumerate(label["resources"]):
        paths += [f"/resources/{i}/type", *(f"/resources/{i}/properties/{key}" for key in item["properties"]),
                  *(f"/resources/{i}/depends_on/{n}" for n in range(len(item["depends_on"])))]
    return label | {"evidence": [dict(path=path, source="turn:0", quote=text) for path in paths]}


def resources(result):
    return load_hcl(result["files"]["main.tf"])["resource"]


def answer(result, value=None):
    q = result["questions"][0]
    return resolve_answer(q, value or "default")


RULE = dict(from_port=22, to_port=22, protocol="tcp", cidr_blocks=["0.0.0.0/0"])


class BlueprintTests(unittest.TestCase):
    def assertQuestion(self, result):
        self.assertEqual("WAITING_FOR_INPUT", result["status"])
        self.assertIn(len(result["questions"]), range(1, 4))
        for q in result["questions"]:
            self.assertTrue(q["id"] and q["path"] and q["prompt"])
            self.assertIn(len(q["options"]), range(2, 5))
            if q["path"] == "/region":
                self.assertFalse(any(o.get("recommended") for o in q["options"]))
                self.assertEqual(1, sum(o.get("fallback", False) for o in q["options"]))
            else:
                self.assertEqual(1, sum(o.get("recommended", False) for o in q["options"]))
            self.assertTrue(all(o["label"] and o["description"] for o in q["options"]))

    def test_every_resource_and_explicit_reference(self):
        label = blueprint(
            row("ec2.vpc", "v", cidr_block="10.1.0.0/16", enable_dns_hostnames=True),
            row("ec2.subnet", "s", "v", availability_zone="us-east-1b"),
            row("ec2.internet_gateway", "igw", "v"), row("ec2.route_table", "rt", "v"),
            row("ec2.route", "internet", "rt", "igw"), row("ec2.route_table_association", "a", "rt", "s"),
            row("ec2.eip", "ip"), row("ec2.nat_gateway", "nat", "ip", "s"),
            row("ec2.route", "other", "rt", "nat", destination_cidr_block="10.2.0.0/16"),
            row("ec2.security_group", "g", "v", name="app"), row("ec2.security_group", "h", "v"),
            row("ec2.security_group_rule", "rule", "g", type="ingress", **RULE),
            row("ec2.instance", "vm", "g", "h", "s", "profile", image_id="ami-01234567", key_name="demo-key"),
            row("ec2.eip", "address", "vm"),
            row("iam.role", "role", name="example"), row("iam.instance_profile", "profile", "role"),
            row("iam.policy", "policy", name="example-policy"),
            row("iam.role_policy_attachment", "attach", "role", "policy"),
            row("iam.role_policy", "inline", "role", name="inline"),
            row("s3.bucket", "logs", name="sample-logs-99", versioning={"versioning_configuration": [{"status": "Enabled"}]},
                server_side_encryption_configuration={"rule": [{"apply_server_side_encryption_by_default": [{"sse_algorithm": "aws:kms"}]}]}),
            row("dynamodb.table", "orders", billing_mode="PROVISIONED", hash_key="pk", range_key="sk",
                server_side_encryption=[{"enabled": True}], point_in_time_recovery=[{"enabled": True}],
                ttl=[{"enabled": True}], tags={"Environment": "dev"}))
        original = deepcopy(label)
        self.assertEqual(set(PROPERTIES) - set(SERVICES), {r["type"] for r in label["resources"]})
        answers = []
        for prefix in ("policy", "inline"):
            result = build(label, answers)
            self.assertQuestion(result)
            self.assertEqual(prefix + ".permissions", result["questions"][0]["path"])
            answers.append(answer(result, "AmazonDynamoDBReadOnlyAccess"))
        result = build(label, answers)
        self.assertEqual(original, label)
        files = result["files"]
        self.assertEqual([], compare(label, files["main.tf"])[1])
        self.assertIn("ec2.amazonaws.com", files["main.tf"])
        self.assertIn("AmazonDynamoDBReadOnlyAccess", files["main.tf"])
        self.assertNotIn("AdministratorAccess", files["main.tf"])
        data = resources(result)
        self.assertEqual("0.0.0.0/0", data["aws_route"]["internet"]["destination_cidr_block"])
        self.assertEqual(ref("aws_instance.vm.id"), data["aws_eip"]["address"]["instance"])
        self.assertEqual(ref("aws_nat_gateway.nat.id"), data["aws_route"]["other"]["nat_gateway_id"])
        self.assertEqual(ref("aws_iam_policy.policy.arn"), data["aws_iam_role_policy_attachment"]["attach"]["policy_arn"])
        self.assertEqual(["pk", "sk"], [a["name"] for a in data["aws_dynamodb_table"]["orders"]["attribute"]])
        graph = json.loads(files["graph.json"])
        self.assertEqual(len(label["resources"]), len(graph["nodes"]))
        self.assertEqual(sum(len(r["depends_on"]) for r in label["resources"]),
                         sum(e["kind"] == "references" for e in graph["edges"]))
        self.assertEqual([("aws_nat_gateway.nat", "aws_internet_gateway.igw")],
                         [(e["from"], e["to"]) for e in graph["edges"] if e["kind"] == "traffic"])
        ET.fromstring(files["architecture.drawio"])
        self.assertNotIn("template.yaml", files)
        self.assertEqual("UNPRICED", next(l for l in json.loads(files["monthly-cost.json"])["lines"]
                                                if l["address"] == "aws_nat_gateway.nat")["status"])
        self.assertEqual(1, files["README.md"].count("not available for this package"))
        for name, meta in json.loads(files["manifest.json"])["artifacts"].items():
            self.assertEqual(meta["sha256"], sha256(files[name]))

    def test_private_defaults_and_count(self):
        label = blueprint(row("ec2.instance", "servers", count=3, availability_zone="us-west-2a"),
                          row("s3.bucket", "storage"), region=None)
        result = build(label)
        self.assertEqual(result["files"], build(label)["files"])
        data = resources(result)
        vm = data["aws_instance"]["servers"]
        self.assertEqual(3, vm["count"])
        self.assertEqual("us-west-2a", data["aws_subnet"]["default_ec2_subnet"]["availability_zone"])
        self.assertFalse(vm["associate_public_ip_address"])
        self.assertEqual("required", vm["metadata_options"]["http_tokens"])
        self.assertTrue(vm["root_block_device"]["encrypted"])
        self.assertNotIn("ingress", result["files"]["main.tf"])
        self.assertTrue(all(data["aws_s3_bucket_public_access_block"]["storage"][key] for key in PUBLIC_ACCESS_FLAGS))
        self.assertIn("AES256", result["files"]["main.tf"])
        self.assertTrue(all(x["field"] and x["reason"] and "value" in x for x in result["assumptions"]))
        self.assertTrue({"servers.ami", "servers.instance_type", "servers.subnet_id", "region"} <=
                        {x["field"] for x in result["assumptions"]})
        self.assertFalse(any(c["status"] == "WARNING" for c in result["report"]["checks"]))
        service = MonthlyCostService(Mock(get=Mock(return_value=result)), Mock())
        with self.assertRaises(RequestError):
            service.get("run")

    def test_bucket_projection_and_warnings(self):
        label = blueprint(row("s3.bucket", "logs", public_access_block={"block_public_policy": False}))
        with patch("iac_agent.cloudformation.subprocess.run", return_value=Mock(returncode=0)):
            result = build(label)
        self.assertIn("BlockPublicPolicy: false", result["files"]["template.yaml"])
        self.assertIn("monthly-cost.json", result["files"])
        self.assertIn("block_public_policy = false", [c.get("evidence", {}).get("reason") for c in result["report"]["checks"]])
        result = build(blueprint(row("ec2.security_group", "g", ingress=[RULE]),
                                 row("ec2.security_group", "h"),
                                 row("ec2.security_group_rule", "out", "h", type="egress", **RULE),
                                 row("ec2.instance", "vm", "g", associate_public_ip_address=True)))
        warnings = [c["evidence"] for c in result["report"]["checks"] if c["status"] == "WARNING"]
        self.assertEqual({"aws_security_group.g", "aws_security_group_rule.out", "aws_instance.vm"},
                         {w["terraform_address"] for w in warnings})
        self.assertIn("0.0.0.0/0 · tcp 22-22", str(warnings))

    def test_ambiguity_and_mention_order(self):
        subnets = [row("ec2.subnet", "second"), row("ec2.subnet", "first", cidr_block="10.0.0.0/24")]
        label = blueprint(*subnets, row("ec2.instance", "vm"))
        pending = build(label)
        self.assertQuestion(pending)
        data = resources(build(label, [answer(pending, "first")]))
        self.assertEqual(ref("aws_subnet.first.id"), data["aws_instance"]["vm"]["subnet_id"])
        self.assertEqual("10.0.1.0/24", data["aws_subnet"]["second"]["cidr_block"])
        label["resources"].append(row("ec2.instance", "vm2"))
        vm = resources(build(label))["aws_instance"]
        self.assertEqual(ref("aws_subnet.second.id"), vm["vm"]["subnet_id"])
        self.assertEqual(ref("aws_subnet.first.id"), vm["vm2"]["subnet_id"])

    def test_policy_can_be_deferred_without_a_dangling_attachment(self):
        label = blueprint(row("iam.role", "r"), row("iam.policy", "p"), row("iam.role_policy_attachment", "a", "r", "p"))
        first = build(label)
        self.assertQuestion(first)
        answers = [answer(first, "lambda")]
        second = build(label, answers)
        self.assertQuestion(second)
        result = build(label, answers + [answer(second, "later")])
        self.assertIn("lambda.amazonaws.com", result["files"]["main.tf"])
        self.assertNotIn("aws_iam_role_policy_attachment", result["files"]["main.tf"])
        self.assertEqual(["p", "a"], result["requirements"]["deferred"])
        self.assertIn("Not created, waiting for your decision: IAM policy, policy attachment.", result["assistant_message"])

    def test_contract_rejects_hostile_or_mistyped_values(self):
        for bad in ('${file("secret")}', '%{ if true }', '<<-EOF', 'x'*2049, '\0'):
            with self.subTest(bad=bad), self.assertRaises(AgentError):
                build(blueprint(row("ec2.vpc", "v", tags={"Name": bad})))
        for props in (dict(count=True), dict(count=0), dict(count=33), dict(associate_public_ip_address="false"),
                      dict(tags={"Name": 1}), dict(user_data="arbitrary"), dict(ingress=[RULE])):
            with self.subTest(props=props), self.assertRaises(AgentError):
                build(blueprint(row("ec2.instance", "vm", **props)))
        for invalid in (blueprint(row("ec2.vpc", "v"), row("ec2.vpc", "v")),
                        blueprint(row("ec2.subnet", "s", "missing")),
                        blueprint(row("ec2.vpc", "v"), ready=False),
                        blueprint(row("ec2.vpc", "v"), extra=True),
                        blueprint(row("s3.bucket", "bucket", public_access_block={"other": True}))):
            with self.assertRaises(AgentError):
                validate_blueprint(invalid)

    def test_names_missing_parts_in_both_languages(self):
        for label, missing in [(blueprint(row("lambda.function", "fn")), "Lambda"),
                               (blueprint(row("ec2.instance", "vm", user_data="script")), "ec2.instance.user_data"),
                               (blueprint(row("ec2.vpc", "v", "s"), row("ec2.subnet", "s")), "ec2.vpc.depends_on")]:
            with self.assertRaises(AgentError) as raised:
                build(label)
            for lang in ("en", "vi"):
                self.assertIn(missing, explain(str(raised.exception), lang))

    def test_independent_review_fails_on_mutations(self):
        label = blueprint(row("ec2.vpc", "v"), row("ec2.subnet", "s", "v"), row("ec2.subnet", "other", "v"),
                          row("ec2.security_group", "g", "v"), row("ec2.instance", "vm", "g", "s", count=2,
                                                                    tags={"Name": "demo"}))
        source = build(label)["files"]["main.tf"]
        for before, after in [('= 2', '= 3'), ('"demo"', '"changed"'), ('aws_subnet.s.id', 'aws_subnet.other.id'),
                              ('"vm"', '"other"'), ('aws_security_group.g.id', 'aws_security_group.fake.id')]:
            with self.subTest(before=before):
                self.assertIn(before, source)
                self.assertTrue(compare(label, source.replace(before, after))[1])

    def test_subnet_question_from_contract_and_region_default(self):
        choices = [{"value": "10.0.1.0/24", "label": "A", "description": "first", "recommended": True},
                   {"value": "10.0.2.0/24", "label": "B", "description": "second"}]
        label = blueprint(row("ec2.subnet", "s1", cidr_block=choices[0]["value"]),
                          row("ec2.subnet", "s2", cidr_block=choices[1]["value"]),
                          row("ec2.instance", "vm"), region=None, ready=False, constraints={"require_fixed_region": True},
                          questions=[dict(path="/resources/2/properties/subnet", question="Which subnet?",
                                          blocking=True, options=choices)])
        pending = build(label)
        self.assertQuestion(pending)
        answers = [answer(pending, "10.0.2.0/24")]
        region = build(label, answers)
        self.assertQuestion(region)
        result = build(label, answers + [answer(region, "Tokyo")])
        self.assertEqual(ref("aws_subnet.s2.id"), resources(result)["aws_instance"]["vm"]["subnet_id"])
        self.assertEqual("ap-northeast-1", json.loads(result["files"]["graph.json"])["region"])
        choices[1]["recommended"] = True
        with self.assertRaises(AgentError):
            build(label)

    def test_implicit_route_and_association_endpoints(self):
        label = blueprint(row("ec2.vpc", "v"), row("ec2.subnet", "sub"), row("ec2.route_table", "rt"),
                          row("ec2.internet_gateway", "gateway"), row("ec2.route", "route"),
                          row("ec2.route_table_association", "association"))
        result = build(label)
        data = resources(result)
        self.assertEqual(ref("aws_internet_gateway.gateway.id"), data["aws_route"]["route"]["gateway_id"])
        self.assertEqual(ref("aws_route_table.rt.id"), data["aws_route"]["route"]["route_table_id"])
        association = data["aws_route_table_association"]["association"]
        self.assertEqual(ref("aws_subnet.sub.id"), association["subnet_id"])
        self.assertEqual(ref("aws_route_table.rt.id"), association["route_table_id"])
        self.assertTrue({"association.subnet_id", "association.route_table_id", "route.route_table_id",
                         "route.gateway_id", "route.destination_cidr_block"} <=
                        {a["field"] for a in result["assumptions"]})

    def test_conflicting_ranges_and_zones_are_not_replaced(self):
        for label in (blueprint(row("ec2.subnet", "a", cidr_block="10.0.0.0/24"),
                                row("ec2.subnet", "b", cidr_block="10.0.0.0/25")),
                      blueprint(row("ec2.subnet", "s", availability_zone="us-east-1a"),
                                row("ec2.instance", "vm", availability_zone="us-east-1b")),
                      blueprint(row("ec2.vpc", "a"), row("ec2.vpc", "b"), row("ec2.route_table", "t", "a"),
                                row("ec2.subnet", "s", "b"), row("ec2.route_table_association", "assoc", "s", "t"))):
            with self.assertRaises(AgentError):
                build(label)

    def test_unsupported_projection_requires_a_choice(self):
        label = blueprint(row("ec2.instance", "vm"), row("ec2.eip", "address", "vm"), output_format="cloudformation")
        pending = build(label)
        self.assertQuestion(pending)
        with self.assertRaises(AgentError):
            build(label, [answer(pending, "stop")])
        result = build(label, [answer(pending)])
        self.assertNotIn("template.yaml", result["files"])
        self.assertIn("CloudFormation — not available for this package", result["files"]["README.md"])

    def test_rendered_package_rejects_a_changed_relation(self):
        label = blueprint(row("ec2.vpc", "v"), row("ec2.subnet", "s", "v"))
        source = build(label)["files"]["main.tf"]
        with patch("iac_agent.blueprint.render_hcl", return_value=source.replace("aws_vpc.v.id", "aws_vpc.x.id")):
            with self.assertRaisesRegex(AgentError, "s.vpc_id"):
                build(label)

    def test_service_resumes_stored_blueprint(self):
        model = Mock()
        model.name = "fixture"
        model.generate.return_value = quoted(blueprint(
            row("iam.role", "r"), row("iam.role_policy_attachment", "a", "r")), "Tạo vai trò IAM")
        with tempfile.TemporaryDirectory() as temp:
            service = RunService(RunStore(Path(temp) / "runs.db"), Workflow(intake_model=model, intake_mode="blueprint"))
            try:
                key = service.create({"text": "Tạo vai trò IAM"}, None)["run_id"]
                for expected in ("WAITING_FOR_INPUT", "SUCCEEDED"):
                    for _ in range(250):
                        run = service.store.get(key)
                        if run["status"] in ("WAITING_FOR_INPUT", "FAILED", "SUCCEEDED"):
                            break
                        time.sleep(.02)
                    self.assertEqual(expected, run["status"], run.get("error"))
                    if expected == "WAITING_FOR_INPUT":
                        q = run["question_set"]
                        self.assertIn("Dịch vụ", q["questions"][0]["prompt"])
                        service.answer(key, dict(question_set_id=q["id"], expected_run_version=run["run_version"],
                            answers=[dict(question_id=q["questions"][0]["id"], value="Use defaults for the rest")]), None)
                self.assertEqual(1, model.generate.call_count)
                self.assertNotIn("arn:aws:iam::aws:policy", run["files"]["main.tf"])
                self.assertEqual(["a"], run["requirements"]["deferred"])
            finally:
                service.close()

    def test_region_is_asked_never_guessed(self):
        pending = build(blueprint(row("s3.bucket", "b"), region=None))
        self.assertQuestion(pending)
        self.assertEqual("/region", pending["questions"][0]["path"])

    def test_nothing_decided_is_not_a_package(self):
        label = blueprint(row("iam.policy", "q"))
        with self.assertRaises(AgentError) as error:
            build(label, [answer(build(label))])
        self.assertIn("chưa được quyết định", explain(str(error.exception), "vi"))

    def test_public_gateway_waits_for_internet_access(self):
        network = [row("ec2.vpc", "v"), row("ec2.subnet", "s", "v"), row("ec2.eip", "ip"),
                   row("ec2.nat_gateway", "nat", "s", "ip")]
        added = build(blueprint(*network))
        self.assertEqual(ref("aws_vpc.v.id"), resources(added)["aws_internet_gateway"]["default_igw_v"]["vpc_id"])
        self.assertIn("default_igw_v", [a["field"] for a in added["assumptions"]])
        given = resources(build(blueprint(*network, row("ec2.internet_gateway", "igw", "v"))))
        self.assertEqual(["igw"], list(given["aws_internet_gateway"]))
        self.assertEqual(["${aws_internet_gateway.igw}"], [str(v) for v in given["aws_nat_gateway"]["nat"]["depends_on"]])
        attached = resources(build(blueprint(row("ec2.instance", "vm"), row("ec2.eip", "ip", "vm"))))
        self.assertEqual(1, len(attached["aws_internet_gateway"]))

    def test_conflicts_that_only_aws_would_report(self):
        network = [row("ec2.vpc", "v"), row("ec2.subnet", "s", "v"), row("ec2.route_table", "t", "v"),
                   row("ec2.internet_gateway", "g", "v")]
        for extra, reason in (
            ([row("ec2.route", "a", "t", "g"), row("ec2.route", "b", "t", "g")], "destination_cidr_block"),
            ([row("ec2.route_table_association", n, "s", "t") for n in "ab"], "subnet_id"),
            ([row("ec2.internet_gateway", "g2", "v")], "internet_gateway.vpc_id"),
            ([row("ec2.security_group", "sg", "v", ingress=[RULE]),
              row("ec2.security_group_rule", "r", "sg", type="ingress", **RULE)], "inline"),
            ([row("ec2.security_group", "sg", "v"), *(row("ec2.security_group_rule", n, "sg", type="ingress", **RULE)
                                                      for n in "ab")], "duplicate"),
        ):
            with self.subTest(reason), self.assertRaises(AgentError) as error:
                build(blueprint(*network, *extra))
            self.assertIn(reason, str(error.exception))
            self.assertNotIn("ec2.", explain(str(error.exception), "vi"))

    def test_undescribed_rules_get_distinct_ports_or_wait(self):
        label = blueprint(row("ec2.security_group", "sg"), *(row("ec2.security_group_rule", n, "sg") for n in ("r1", "r2", "r3")))
        answers = []
        while (result := build(label, answers))["status"] == "WAITING_FOR_INPUT":
            self.assertQuestion(result)
            answers.append(answer(result))
        self.assertEqual([443, 80], [r["from_port"] for r in resources(result)["aws_security_group_rule"].values()])
        self.assertEqual(["r3"], result["requirements"]["deferred"])

    def test_model_may_neither_omit_nor_invent(self):
        text = "Create a VPC and an internet gateway in us-east-1"
        complete = [row("ec2.vpc", "v"), row("ec2.internet_gateway", "g", "v")]

        def generate(label):
            model = Mock()
            model.name = "fixture"
            model.generate.return_value = label
            return Workflow(intake_model=model, intake_mode="blueprint").run(text, [], lambda *_: None)

        self.assertEqual("SUCCEEDED", generate(quoted(blueprint(*complete), text))["status"])
        for name, bad in {
            "omitted": quoted(blueprint(complete[0]), text),
            "invented quote": quoted(blueprint(*complete), "Create an EC2 instance"),
            "no evidence": quoted(blueprint(*complete), text) | {"evidence": []},
            "invented property": quoted(blueprint(*complete), text) | {
                "resources": [row("ec2.vpc", "v", cidr_block="10.9.0.0/16"), complete[1]]},
        }.items():
            with self.subTest(name), self.assertRaises(AgentError) as error:
                generate(bad)
            self.assertEqual("MODEL_OUTPUT_INVALID", error.exception.code)


if __name__ == "__main__":
    unittest.main()
