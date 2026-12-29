"""A requested part is either built or named; it never disappears from a success."""

import unittest

from iac_agent.conversation import assistant_turn
from iac_agent.coverage import explain, quantity, uncovered
from iac_agent.hcl import load_hcl
from iac_agent.providers import AgentError
from iac_agent.workflow import Workflow

REGION = [{"question_id": "region", "value": "us-east-1"}]


def run(text, answers=REGION):
    return Workflow().run(text, answers, lambda *_: None)


class CoverageTests(unittest.TestCase):
    def refused(self, text, *parts, answers=REGION):
        with self.subTest(text), self.assertRaises(AgentError) as error:
            run(text, answers)
        for part in parts:
            self.assertIn(part, str(error.exception))

    def test_missing_parts_are_named(self):
        self.refused("Tạo một VPC, kèm theo hai subnet và một internet gateway.", "internet gateway")
        self.refused("Tạo VPC 10.0.0.0/16, thêm một security group mở TCP port 80.", "open port", "security group")
        self.refused("Create an IAM role and attach a policy.", "IAM")
        self.refused("Create an EC2 instance, isolated, with a public IP address.", "public IP")
        self.refused("Create a VPC with two route tables.", "multiple route tables")
        self.refused("Mình muốn dựng 5 con EC2 cô lập.", "multiple EC2")
        self.refused("Create an S3 bucket with BlockPublicAcls and BlockPublicPolicy disabled.", "S3 công khai")
        self.refused("Create an isolated VPC in us-east-1a.", "Availability Zone")

    def test_negated_parts_do_not_block(self):
        facts = {"ec2": True}
        for text in ("EC2 cô lập, không inbound, không NAT", "no NAT, internet gateway or SSH", "EC2 không mở port nào",
                     "VPC without a NAT gateway", "không có public IP", "thêm NAT gateway\nLatest explicit change: bỏ NAT gateway"):
            with self.subTest(text):
                self.assertEqual([], uncovered(text, [], facts))
        self.assertEqual(["internet gateway"], uncovered("không cần NAT nhưng thêm internet gateway", [], facts))
        self.assertEqual(["NAT gateway"], uncovered("no NAT\nLatest explicit change: add a NAT gateway", [], facts))

    def test_a_model_cannot_drop_a_part_either(self):
        workflow = Workflow()
        workflow._intake = lambda *_: ({"vpc": True, "region": "us-east-1"}, [])
        with self.assertRaises(AgentError) as error:
            workflow.run("Create a VPC and a NAT gateway", [], lambda *_: None)
        self.assertIn("NAT gateway", str(error.exception))

    def test_subnet_count_and_ranges(self):
        def ranges(text):
            resources = load_hcl(run(text)["files"]["main.tf"])["resource"]
            return resources["aws_vpc"]["app"]["cidr_block"], [s["cidr_block"] for s in resources["aws_subnet"].values()]

        self.assertEqual(("10.42.0.0/16", ["10.42.0.0/20", "10.42.16.0/20"]), ranges("Tạo một VPC và hai subnet."))
        expected = "10.0.0.0/16", ["10.0.1.0/24"]
        for text in ("Tạo một VPC dùng dải 10.0.0.0/16, kèm theo một subnet dùng dải 10.0.1.0/24 trong VPC đó.",
                     "Create a VPC with CIDR 10.0.0.0/16 and a subnet with CIDR 10.0.1.0/24 in the VPC.",
                     "VPC 10.0.0.0/16, subnet 10.0.1.0/24"):
            with self.subTest(text):
                self.assertEqual(expected, ranges(text))
        vpc, subnets = ranges("Create a VPC with CIDR 10.0.0.0/16 and two subnets, the second with CIDR 10.0.2.0/24.")
        self.assertEqual("10.0.0.0/16", vpc)
        self.assertEqual(2, len(subnets))
        self.assertIn("10.0.2.0/24", subnets)
        self.assertEqual(4, quantity("bốn subnet, subnet thứ hai riêng tư", "subnets?"))

    def test_bucket_name_is_kept(self):
        source = run("Tạo một bucket S3 đặt tên là events-logs-08.")["files"]["main.tf"]
        self.assertIn('"events-logs-08"', source)

    def test_reply_names_parts_but_not_model_text(self):
        message = "Ngoài catalog: internet gateway; open port; secret text from a model"
        vietnamese = explain(message, "vi")
        self.assertIn("internet gateway, mở port.", vietnamese)
        self.assertNotIn("secret", vietnamese)
        self.assertIsNone(explain("Ngoài catalog: something else", "en"))
        turn = assistant_turn(dict(status="FAILED", text="Create S3", answers=[],
                                   error=dict(code="UNSUPPORTED_REQUIREMENT", message="Ngoài catalog: S3 công khai")))
        self.assertIn("public S3 access", turn["error"]["message"])


if __name__ == "__main__":
    unittest.main()
