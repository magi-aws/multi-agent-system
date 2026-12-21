"""Regression checks for source expansion integrity and leakage boundaries."""

import io
import json
from pathlib import Path
import tempfile
import unittest

import blueprint_data
import terraform_source_expansion as source


def row(code, repo="new/project"):
    return {
        "provider_family": "aws", "license": "MIT", "repo": repo,
        "resource_types": ["aws_sqs_queue"], "file_path": "queue.tf",
        "instruction": "Create the explicitly requested queue.", "input": "",
        "output": code,
    }


QUEUE = 'resource "aws_sqs_queue" "work" { name = "work" }\n'


def raw(value):
    return (json.dumps(value) + "\n").encode()


class SourceExpansion(unittest.TestCase):
    def discover(self, rows, known=(), exclusions=()):
        output = io.StringIO()
        found, report = source.discover_rows([raw(r) for r in rows], known, set(exclusions), output)
        return found, report, [json.loads(line) for line in output.getvalue().splitlines()]

    def test_census_does_not_stop_at_selection_limit(self):
        rows = [row(QUEUE), row(QUEUE.replace('"work"', '"other"')), {"provider_family": "azure"}]
        found, report, audit = self.discover(rows)
        self.assertEqual(len(source.selection(found, [], 1)), 1)
        self.assertEqual(report["census"]["source_rows"], 3)
        self.assertTrue(report["reached_eof"])
        self.assertEqual(len(audit), 3)
        self.assertEqual(report["census"]["reason:NOT_AWS"], 1)

    def test_original_pair_bytes_preserved_and_never_labels(self):
        original = row(QUEUE)
        original["input"] = "  Không thêm DLQ.\n"
        found, _, _ = self.discover([original])
        seed = found[0]
        self.assertEqual(seed["files"]["main.tf"], QUEUE)
        self.assertEqual(seed["source_request"]["input"], original["input"])
        self.assertEqual(seed["provenance"]["source_row_sha256"], source.sha(raw(original)))
        self.assertFalse(seed["discovery"]["training_ready"])
        self.assertIsNone(seed["discovery"]["independent_group"])
        self.assertNotIn("blueprint", seed)

    def test_known_and_exact_external_programs_not_new_sources(self):
        known = source.candidate(row(QUEUE), raw(row(QUEUE)), 1, set())
        found, report, _ = self.discover([row(QUEUE)], [known])
        self.assertEqual(found, [])
        self.assertEqual(report["census"]["reason:ALREADY_IN_SOURCE_BANK"], 1)
        fp = blueprint_data.code_fingerprint(QUEUE, "terraform")
        found, report, _ = self.discover([row(QUEUE)], exclusions={('terraform', fp)})
        self.assertEqual(found, [])
        self.assertEqual(report["census"]["reason:Benchmark code collision"], 1)

    def test_module_and_unsupported_managed_resources_not_silently_dropped(self):
        module = QUEUE + '\nmodule "hidden" { source = "./other" }\n'
        unsupported = QUEUE + '\nresource "aws_eks_cluster" "hidden" { name = "x" }\n'
        found, report, _ = self.discover([row(module), row(unsupported)])
        self.assertEqual(found, [])
        self.assertEqual(report["census"]["reason:MODULE_GRAPH_REQUIRES_PROJECT_CONTEXT"], 1)
        self.assertEqual(report["census"]["REJECTED_OR_ALREADY_KNOWN"], 2)

    def test_checksum_detects_incomplete_or_modified_snapshot(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "train.jsonl"
            payload = raw(row(QUEUE))
            path.write_bytes(payload)
            source.verify_file(path, len(payload), source.sha(payload))
            path.write_bytes(payload[:-1])
            with self.assertRaises(ValueError):
                source.verify_file(path, len(payload), source.sha(payload))
            path.write_bytes(payload[:-1] + b'x')
            with self.assertRaises(ValueError):
                source.verify_file(path, len(payload), source.sha(payload))

    def test_external_malformed_cells_remain_explicit_and_source_is_hash_bound(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            # A valid CSV cell containing malformed HCL; there is no parsed clearance.
            one = b'Reference output\n"resource invalid {"\n'
            two = b'type,initial,expected\ncloudformation,,\n'
            (root / "iac-eval.csv").write_bytes(one)
            (root / "multi-iac-eval.csv").write_bytes(two)
            manifest = {"datasets": [{"source": name, "sha256": source.sha(data), "records": 1} for name, data in [("iac-eval", one), ("multi-iac-eval", two)]]}
            path = root / "manifest.json"
            path.write_text(json.dumps(manifest))
            _, report = source.benchmark_fingerprints(path, root)
            self.assertEqual(report[0]["parse_failure_cells"], 1)
            (root / "iac-eval.csv").write_bytes(one + b'\n')
            with self.assertRaises(ValueError):
                source.benchmark_fingerprints(path, root)


if __name__ == "__main__":
    unittest.main()
