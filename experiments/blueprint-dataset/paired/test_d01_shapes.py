"""Small native-shape fixtures. No benchmark files or project providers required."""

import json
import unittest

from d01_shapes import compare, extract, hint, program, template

TF = "terraform"
CFN = "cloudformation"


class NativeShapeTest(unittest.TestCase):
    def test_retains_routes_unknown_types_multiplicity_and_nested_keys(self):
        source = """
resource "aws_route" "a" { route_table_id = var.table }
resource "aws_route" "b" { route_table_id = var.table }
resource "unknown_helper" "h" {
  unmodeled = { inner = "example" }
}
data "archive_file" "zip" { output_path = "unused" }
module "m" { source = "./never-loaded" }
"""
        meta, features = extract(source, TF)
        self.assertEqual(meta["declarations"], 5)
        self.assertEqual(features[("resource", hint("aws_route"), "routetableid")], 2)
        self.assertIn(("resource", "unknown_helper", "unmodeled"), features)
        self.assertIn(("data", "archive_file", "outputpath"), features)
        for change in (
            source.replace("inner", "renamed"),
            source.replace("unknown_helper", "other_helper"),
            source.replace(source.splitlines()[1], ""),
        ):
            self.assertNotEqual(meta["native"], extract(change, TF)[0]["native"])

    def test_project_context_is_separate(self):
        code = 'resource "aws_vpc" "v" { cidr_block = var.cidr }'
        a = extract(code, TF)[0]
        b = extract(code + '\noutput "network" { value = aws_vpc.v.id }', TF)[0]
        self.assertEqual(a["native"], b["native"])
        self.assertNotEqual(a["structure"], b["structure"])
        self.assertNotEqual(a["parsed"], b["parsed"])

    def test_cross_format_alias_and_common_type(self):
        left = program(
            'resource "aws_instance" "vm" { ami = var.image }', TF, "", id="a"
        )
        code = """
Resources:
  VM:
    Type: AWS::EC2::Instance
    Properties:
      ImageId: !Ref Image
"""
        right = program(code, CFN, "", id="b")
        lead = compare(left, right)
        self.assertTrue(lead["cross_format"])
        self.assertIn("comparable", lead["reasons"])
        self.assertNotIn("native", lead["reasons"])
        self.assertIsNone(
            compare(left, program(code.replace("ImageId", "KeyName"), CFN, "", id="c"))
        )
        self.assertEqual(hint("awscc_ec2_route"), hint("AWS::EC2::Route"))

    def test_partial_overlap_requires_multiple_distinct_fields(self):
        left = 'resource "custom_service" "x" { one=1 two=2 three=3 four=4 }'
        right = 'resource "custom_service" "y" { one=5 two=6 three=7 four=8 five=9 six=10 seven=11 eight=12 }'
        lead = compare(program(left, TF, "", id="a"), program(right, TF, "", id="b"))
        self.assertIn("field_containment", lead["reasons"])
        self.assertNotIn("fields", lead["reasons"])

    def test_custom_tag_is_opaque_and_no_raw_code_is_reported(self):
        code = """
Resources:
  Inner:
    Type: Custom::Example
    Properties:
      Path: !Rain::Embed secret-test-path
"""
        meta, *_ = program(code, CFN, "")
        self.assertTrue(meta["legacy_parse_error"])
        self.assertNotIn("error", meta)
        self.assertNotIn("secret-test-path", json.dumps(meta))
        self.assertNotEqual(
            meta["native"],
            extract(code.replace("Rain::Embed", "Ref"), CFN)[0]["native"],
        )

    def test_invalid_cases_are_retained_without_payloads(self):
        for code, error in [
            ("Resources: {X: {Type: private, Type: conflicting}}", "DuplicateKey"),
            ("Resources: {X: {Unexpected: private}}", "MissingResourceType"),
            ("Resources: {X: [private", "ParserError"),
        ]:
            meta, *_ = program(code, CFN, "")
            self.assertEqual(meta["error"], error)
            self.assertNotIn("native", meta)
            self.assertNotIn("private", json.dumps(meta))

    def test_template_names_and_lexical_request(self):
        self.assertIsNone(template("main.tf"))
        self.assertEqual(template("A/Y.yaml"), template("y.yaml_3"))
        phrase = "Tạo hàng đợi riêng cho ứng dụng"
        left = program('resource "x" "a" {}', TF, phrase, id="a")
        right = program('module "example" {}', TF, phrase, id="b")
        self.assertEqual(compare(left, right)["reasons"], ["request"])


if __name__ == "__main__":
    unittest.main()
