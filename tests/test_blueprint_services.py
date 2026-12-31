"""Application stacks go through the same HCL round trip as the offline composer."""
import json
import unittest

from test_blueprint import blueprint, resources, row
from iac_agent.blueprint import build
from iac_agent.blueprint_contract import SERVICES
from iac_agent.blueprint_render import Plan
from iac_agent.blueprint_review import compare
from iac_agent.costs.public import PublicPricing
from iac_agent.diagram import permission
from iac_agent.diagram_rules import layout, read
from iac_agent.providers import AgentError
from iac_agent.terraform import ref


def answers(result):
    return [dict(question_id=q["id"], value=next(o["value"] for o in q["options"] if o.get("recommended") or o.get("fallback")))
            for q in result["questions"]]


class ApplicationTests(unittest.TestCase):
    def test_servers_without_a_role_have_no_access_card(self):
        template = {"instance_type": "t3.small", "image_id": "ami", "block_device_mappings": {"ebs": {}},
                    "network_interfaces": {"security_groups": [], "associate_public_ip_address": False}}
        servers = {"aws_launch_template": {"web": template}, "aws_db_instance": {"db": {}},
                   "aws_autoscaling_group": {"web": {"vpc_zone_identifier": ["a"],
                       "launch_template": {"id": "${aws_launch_template.web.id}"}}}}
        self.assertIsNone(permission(servers, "aws_autoscaling_group.web", "aws_db_instance.db"))

    def test_each_type_alone(self):
        self.assertEqual(11, len(SERVICES))
        for t, (kind, _) in SERVICES.items():
            with self.subTest(t=t):
                b = blueprint(row(t, "example"))
                result = build(b)
                if result.get("questions"):
                    result = build(b, answers(result))
                self.assertIn("example", resources(result)[kind])

    def test_batch_and_partial(self):
        b = blueprint(row("elbv2.load_balancer", "lb"), row("ecs.service", "web"), region=None)
        pending = build(b)
        self.assertEqual(["lb.internal", "web.network", "/region"], [q["path"] for q in pending["questions"]])
        a = answers(pending)
        result = build(b, a)
        self.assertEqual(result, build(b, a[:1] + answers(build(b, a[:1]))))
        r = resources(result)
        self.assertTrue(r["aws_lb"]["lb"]["internal"])
        self.assertFalse(r["aws_ecs_service"]["web"]["network_configuration"]["assign_public_ip"])
        self.assertIn("aws_nat_gateway", r)
        self.assertEqual([], layout(result["files"]["architecture.drawio"]))
        a[1]["value"] = "later"
        self.assertNotIn("aws_ecs_service", resources(build(b, a)))

    def test_a_service_is_drawn_in_every_zone_it_runs_in(self):
        zones, rows = "abc", [row("ec2.vpc", "v", cidr_block="10.0.0.0/16")]
        for i, z in enumerate(zones):
            for k, tier in enumerate(("app", "data")):
                rows.append(row("ec2.subnet", tier + z, "v", cidr_block=f"10.0.{k*10+i}.0/24", availability_zone="us-east-1" + z))
        rows += [row("ecs.service", "web", *("app" + z for z in zones), "q", desired_count=2), row("sqs.queue", "q"),
                 row("rds.subnet_group", "g", *("data" + z for z in zones)),
                 row("rds.instance", "db", "g", engine="postgres", multi_az=True)]
        b, a = blueprint(*rows), []
        while (result := build(b, a))["status"] == "WAITING_FOR_INPUT":
            a += answers(result)
        xml = result["files"]["architecture.drawio"]
        cells = read(xml)
        service, database = ([k for k in cells if k.startswith(p)] for p in ("aws_ecs_service.web", "aws_db_instance.db"))
        self.assertEqual(2, len(service))  # Two tasks cannot fill three zones.
        self.assertEqual(["Amazon RDS", "Amazon RDS standby"], sorted(cells[k]["value"] for k in database))
        self.assertEqual(2, len([c for c in cells.values() if c.get("edge") and c["target"] == "aws_db_instance.db"]))
        self.assertEqual([], layout(xml))
        self.assertEqual(sorted(service), sorted(c["source"] for c in cells.values()
                                                 if c.get("edge") and c["target"] == "aws_sqs_queue.q"))
        self.assertIn(("aws_db_instance.db", True), [(c["source"], c["value"] == "Sync replication")
                      for c in cells.values() if c.get("edge") and c["target"].startswith("aws_db_instance.db:")])
        self.assertEqual({"Role: pull image + logs", "Role: read Amazon SQS"},
                         {c["value"] for k, c in cells.items() if k.startswith("aws_iam_role.")})
        # Role icons wait in the hidden layer. Each line carries its own role instead.
        self.assertEqual({"details"}, {c["parent"] for k, c in cells.items() if k.startswith("aws_iam_role.")})
        lines = {(e["from"], e["to"]): e["access"] for e in json.loads(result["files"]["graph.json"])["edges"] if "cell" in e}
        queue = lines["aws_ecs_service.web", "aws_sqs_queue.q"]
        self.assertTrue(queue["role"].startswith("aws_iam_role.worker_"))
        self.assertIn("sqs:ReceiveMessage", queue["actions"])
        logs = next(v for (_, to), v in lines.items() if to.startswith("aws_cloudwatch_log_group."))
        self.assertTrue(logs["role"].startswith("aws_iam_role.execution_"))
        self.assertIsNone(lines["aws_ecs_service.web", "aws_db_instance.db"])  # Signs in with a password.
        price = json.loads(result["files"]["monthly-cost.json"])["lines"]
        self.assertEqual(["Multi-AZ"], [line["filters"]["deploymentOption"] for line in price if "RDS" in line["label"]])

    def test_public_servers_and_private_postgres(self):
        b = blueprint(row("elbv2.load_balancer", "lb", internal=False), row("elbv2.listener", "listen", "lb", "pool", protocol="HTTPS"),
                      row("elbv2.target_group", "pool", "api", "web", port=8080, health_check=[dict(path="/health")]),
                      row("ec2.instance", "api"), row("ec2.instance", "web"),
                      row("rds.instance", "data", "dbnets", engine="postgres"), row("rds.subnet_group", "dbnets"))
        result = build(b)
        r = resources(result)
        self.assertEqual({"api", "web"}, set(r["aws_lb_target_group_attachment"]))
        self.assertEqual("HTTP", r["aws_lb_listener"]["listen"]["protocol"])
        self.assertIn("No certificate", result["assistant_message"])
        self.assertEqual("instance", r["aws_lb_target_group"]["pool"]["target_type"])
        db = r["aws_db_instance"]["data"]
        self.assertFalse(db["publicly_accessible"])
        self.assertTrue(db["storage_encrypted"] and db["deletion_protection"] and db["manage_master_user_password"])
        self.assertNotIn("password", db)
        self.assertFalse(db["skip_final_snapshot"])
        self.assertEqual(7, db["backup_retention_period"])
        self.assertTrue(db["final_snapshot_identifier"])
        for rule in r["aws_security_group_rule"].values():
            if rule["type"] == "ingress" and rule["from_port"] in (8080, 5432):
                self.assertNotIn("cidr_blocks", rule)
                self.assertIn("source_security_group_id", rule)
        self.assertEqual(2, len({s["availability_zone"] for s in r["aws_subnet"].values()}))
        self.assertIn("data.aws_availability_zones", result["files"]["main.tf"])
        self.assertEqual([], layout(result["files"]["architecture.drawio"]))
        self.assertEqual(2, result["files"]["architecture.drawio"].count('value="Availability Zone:'))
        self.mutations(b, [], result, ["aws_lb.lb.arn", "aws_lb_target_group.pool.arn", "aws_instance.api.id",
                                      "aws_db_subnet_group.dbnets.name", "aws_security_group.lb_sg.id"])

    def mutations(self, b, a, result, links):
        plan = Plan(b, a)
        plan.compile()
        source = result["files"]["main.tf"]
        self.assertFalse(compare(b, source, plan.additions)[1])
        for link in links:
            with self.subTest(link=link):
                self.assertIn(link, source)
                self.assertTrue(compare(b, source.replace(link, link + "_broken"), plan.additions)[1])

    def test_worker_and_price_fallback(self):
        b = blueprint(row("ecs.cluster", "cluster"), row("logs.group", "logs"), row("ecs.task_definition", "task", "logs"),
                      row("ecs.service", "worker", "cluster", "task", "queue", "group", "listen", desired_count=2),
                      row("sqs.queue", "queue"), row("elbv2.load_balancer", "lb", internal=True),
                      row("elbv2.target_group", "group"), row("elbv2.listener", "listen", "group", "lb"))
        a = answers(build(b))
        result = build(b, a)
        r = resources(result)
        self.assertEqual("ip", r["aws_lb_target_group"]["group"]["target_type"])
        self.assertIn(ref("aws_lb_listener.listen"), r["aws_ecs_service"]["worker"]["depends_on"])
        self.assertIn("Replace", result["assistant_message"])
        self.mutations(b, a, result, ["aws_lb_listener.listen", "aws_ecs_cluster.cluster.arn",
            "aws_ecs_task_definition.task.arn", "aws_cloudwatch_log_group.logs.name", "aws_sqs_queue.queue.url",
            "aws_iam_role.execution_task.arn", "aws_nat_gateway.app_nat.id"])
        plan = json.loads(result["files"]["monthly-cost.json"])
        self.assertEqual(4, len(plan["lines"]))
        self.assertTrue(all(line["monthly_cost"] is None for line in plan["lines"]))
        self.assertIsNone(PublicPricing(lambda url: ({}, "")).estimate(plan)["monthly_subtotal"])

    def test_database_exposure_is_explicit(self):
        r = build(blueprint(row("rds.instance", "db", publicly_accessible=True)))
        self.assertIn("publicly accessible", r["assistant_message"])
        self.assertNotIn("aws_security_group_rule", resources(r))

    def test_refusals(self):
        for rows in [(row("ecs.service", "service", launch_type="EC2"),),
                     (row("rds.instance", "db", storage_encrypted=False),),
                     (row("elbv2.target_group", "t", protocol="UDP"),),
                     (row("elbv2.load_balancer", "lb", internal=True, load_balancer_type="network"),
                      row("elbv2.listener", "listen", protocol="HTTP")),
                     (row("ec2.subnet", "s", availability_zone="us-east-1b"),
                      row("ec2.subnet", "t", availability_zone="us-east-1b"), row("rds.subnet_group", "db", "s", "t")),
                     (row("ec2.vpc", "v"), row("ec2.vpc", "w"), row("rds.instance", "db")),
                     (row("rds.instance", "db", "q"), row("sqs.queue", "q"))]:
            with self.subTest(rows=rows), self.assertRaises(AgentError):
                build(blueprint(*rows))

    def test_public_task_has_route_and_no_inbound_grants(self):
        b = blueprint(row("ecs.service", "worker"))
        a = answers(build(b))
        a[0]["value"] = "public"
        r = resources(build(b, a))
        self.assertNotIn("aws_nat_gateway", r)
        self.assertTrue(r["aws_ecs_service"]["worker"]["network_configuration"]["assign_public_ip"])
        self.assertEqual(["egress"], [rule["type"] for rule in r["aws_security_group_rule"].values()])
        self.assertIn("gateway_id", next(iter(r["aws_route"].values())))

    def test_no_unrequested_public_database_from_model(self):
        from test_blueprint import quoted
        from iac_agent.blueprint_contract import grounded

        b = blueprint(row("rds.instance", "db", publicly_accessible=True))
        for text in ("Private RDS", "public ALB and RDS", "Do not create public RDS"):
            with self.subTest(text=text), self.assertRaises(AgentError):
                grounded(quoted(b, text), [text])
        self.assertEqual(b["resources"], grounded(quoted(b, "public RDS"), ["public RDS"])["resources"])

    def test_cost_matches_only_unique_hourly_rate(self):
        b = blueprint(row("elbv2.load_balancer", "edge", internal=True))
        plan = json.loads(build(b)["files"]["monthly-cost.json"])
        dimensions = {"h": dict(unit="Hrs", beginRange="0", endRange="Inf", pricePerUnit={"USD": "0.02"})}
        document = dict(publicationDate="2026-01-01", products={"lb": dict(productFamily="Load Balancer-Application",
                        attributes={"regionCode": "us-east-1"})}, terms={"OnDemand": {"lb": {"on": dict(priceDimensions=dimensions)}}})
        price = PublicPricing(lambda url: (document, "local fixture")).estimate(plan)
        self.assertEqual("14.60", price["monthly_subtotal"])

    def test_https_with_certificate_and_counted_servers(self):
        certificate = "arn:aws:acm:us-east-1:123456789012:certificate/12345678-0000-0000-0000-123456789012"
        b = blueprint(row("elbv2.listener", "listen", protocol="HTTPS", certificate_arn=certificate),
                      row("elbv2.load_balancer", "front", internal=True), row("ec2.instance", "server", count=2))
        r = resources(build(b))
        self.assertEqual(certificate, r["aws_lb_listener"]["listen"]["certificate_arn"])
        self.assertEqual(443, r["aws_lb_listener"]["listen"]["port"])
        attachment = r["aws_lb_target_group_attachment"]["server"]
        self.assertEqual(2, attachment["count"])
        self.assertIn("[count.index]", attachment["target_id"])

    def test_overlapping_target_ingress_is_rejected(self):
        b = blueprint(row("elbv2.load_balancer", "front", internal=True), row("ec2.instance", "vm", "g"),
                      row("ec2.security_group", "g"), row("ec2.security_group_rule", "wide", "g",
                          type="ingress", protocol="tcp", from_port=1, to_port=1000, cidr_blocks=["0.0.0.0/0"]))
        with self.assertRaisesRegex(AgentError, "ingress"):
            build(b)
