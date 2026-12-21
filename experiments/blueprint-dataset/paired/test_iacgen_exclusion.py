import json
import unittest

from iacgen_exclusion import compare, program, normalized, STRONG_REASONS
from iacgen_snapshot import safe_path


TEMPLATE = """AWSTemplateFormatVersion: '2010-09-09'
Parameters:
  Name: {Type: String, Default: demo}
Resources:
  Logs:
    Type: AWS::Logs::LogGroup
    Properties:
      LogGroupName: !Ref Name
      RetentionInDays: 14
Outputs:
  Arn: {Value: !GetAtt Logs.Arn}
"""


class ExclusionEvidence(unittest.TestCase):
    def variant(self, code, identifier):
        return program(code, "cloudformation", "Create the specified log group", id=identifier)

    def test_notation_equivalence_preserves_whole_template(self):
        from d01_shapes import ShapeLoader, yaml
        native = normalized(yaml.load(TEMPLATE, Loader=ShapeLoader))
        result = compare(self.variant(TEMPLATE, "local"), self.variant(json.dumps(native), "benchmark"))
        self.assertIn("intrinsic_normalized", result["reasons"])
        native["Parameters"]["Name"]["Default"] = "production"
        changed = compare(self.variant(TEMPLATE, "local"), self.variant(json.dumps(native), "changed"))
        self.assertTrue(changed)  # Related shape still needs a semantic review.
        self.assertFalse(STRONG_REASONS.intersection(changed["reasons"]))

    def test_changed_values_or_ids_are_not_full_matches(self):
        for changed in (TEMPLATE.replace("Days: 14", "Days: 30"), TEMPLATE.replace("Logs", "OtherLogs")):
            result = compare(self.variant(TEMPLATE, "local"), self.variant(changed, "changed"))
            self.assertTrue(result)
            self.assertFalse(STRONG_REASONS.intersection(result["reasons"]))

    def test_no_empty_code_hash_match_for_request_only_cases(self):
        left = program("", "cloudformation", "one", id="a")
        right = program("", "cloudformation", "two", id="b")
        self.assertIsNone(compare(left, right))
        self.assertNotIn("raw", left[0])

    def test_unknown_tags_and_list_order_stay_distinct(self):
        self.assertEqual(normalized({"!Custom": ["a", "b"]}), {"!Custom": ["a", "b"]})
        self.assertNotEqual(normalized({"!Join": [",", ["a", "b"]]}), normalized({"!Join": [",", ["b", "a"]]}))
        for name in ("../Data/file", "/Data/file", "Data//file", "Data\\file"):
            with self.assertRaises(ValueError):
                safe_path(name)


if __name__ == "__main__":
    unittest.main()
