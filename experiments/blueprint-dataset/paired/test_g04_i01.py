"""Unit and (when present) read-only VM packet checks for the G04 sidecar."""
from collections import Counter
from pathlib import Path
import unittest

import g04_i01 as triage


class ComparisonTest(unittest.TestCase):
    def test_differences_preserve_types_lists_and_parameters(self):
        left = triage.document("""
Parameters: {P: {Type: String, Default: abc}}
Resources:
  One:
    Type: AWS::EC2::VPC
    Properties: {EnableDnsSupport: true, CidrBlock: !Ref P, Tags: [a, b]}
""")
        right = triage.document("""
Parameters: {P: {Type: String, Default: xyz}}
Resources:
  One:
    Type: AWS::EC2::VPC
    Properties: {EnableDnsSupport: 1, CidrBlock: {Ref: P}, Tags: [b, a]}
""")
        self.assertEqual(["One/One=CidrBlock"], list(triage.shared_properties(left, right)))
        self.assertEqual(["/Parameters/P/Default", "/Resources/One/Properties/EnableDnsSupport",
                          "/Resources/One/Properties/Tags"], list(triage.differences(left, right)))

    def test_invalid_reference_kept_ambiguous(self):
        with self.assertRaises(triage.shapes.DuplicateKey):
            triage.document("Resources: {}\nResources: {}")
        with self.assertRaises(triage.yaml.parser.ParserError):
            triage.document("AvailabilityZone: !Select [0, !GetAZs]\nNext: 3")

    def test_stem_screen_counts_only_new_cfn_pairs(self):
        sample = dict(source="sid", fmt="cloudformation", filename="template.json")
        inputs = {"bank:sid": sample, "published": sample, "request": dict(sample, filename=None),
                  "not_cfn": dict(sample, fmt="terraform")}
        cases = {"id": {"filename": "directory/Template.yaml"}}
        old = [{"local": "bank:sid", "benchmark": "id"}]
        self.assertEqual([r["local"] for r in triage.additional_stems(inputs, cases, old)], ["published"])


RESULT = triage.WORK / "g04_i01"


@unittest.skipUnless((RESULT / "content-manifest.json").exists(), "VM sidecar absent")
class BoundReportTest(unittest.TestCase):
    def test_packet_and_holds(self):
        triage.verify_manifest(RESULT, "content-manifest.json")
        report = triage.read(RESULT / "result.json")
        self.assertEqual(report["script_sha256"], triage.sha(Path(triage.__file__).read_bytes()))
        self.assertEqual(report["comparisons"], 570 * 153)
        self.assertEqual(report["raw_token_only_comparisons"], 570 * 7)
        self.assertEqual(len(report["grants_pending"]), 7)
        prior = triage.read(triage.G02)["sources"]
        for name, count in [("sources", 78), ("leads", 348), ("descendants", 264), ("extra-stems", 7)]:
            rows = triage.csv_rows(RESULT / (name + ".csv"))
            self.assertEqual(len(rows), count)
            for row in rows:
                self.assertEqual(row["eligible"], "False")
                self.assertEqual(row["disposition"], prior[row["source"]]["disposition"])
        self.assertFalse(report["formal_benchmark_allowed"] or report["training_ready"])

    def test_leads_and_ambiguities(self):
        original = triage.csv_rows(triage.I01 / "analysis/leads.csv")
        reviewed = triage.csv_rows(RESULT / "leads.csv")
        for old, row in zip(original, reviewed, strict=True):
            for key, value in old.items():
                self.assertEqual(value, row["i01_disposition" if key == "disposition" else key])
            if row["cross_format"] == "True" or row["local"].startswith("pilot:"):
                self.assertEqual("True", row["translation_unresolved"])
            if row["finding"] == "close_variant":
                self.assertTrue(row["disposition"].startswith("exclude_"))
        self.assertEqual(Counter(len(row["changed_paths"].split()) for row in reviewed
                                 if row["finding"] == "close_variant"), {1: 7, 3: 7, 5: 7})
        ambiguous = triage.read(RESULT / "ambiguities.json")
        self.assertEqual({r["id"] for r in ambiguous}, {f"iacgen:{i}" for i in triage.AMBIGUOUS})
        self.assertTrue(all(r["resolution"] == "unresolved" and not r["template_changed"]
                            and not r["valid_reference_claimed"] for r in ambiguous))


if __name__ == "__main__":
    unittest.main()
