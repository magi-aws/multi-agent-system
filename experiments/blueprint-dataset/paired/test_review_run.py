"""Offline, synthetic regression cases. Run from the paired directory."""

import tempfile
import unittest
from pathlib import Path

import review_run as rr


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)

    def test_protected_roots(self):
        bank, pilot, fresh = [
            self.directory / name for name in ("bank", "review-old", "review-new")
        ]
        for d in (bank, pilot, fresh):
            d.mkdir()
        link = self.directory / "review-link"
        link.symlink_to(pilot)
        cfg = dict(bank=bank, pilot=pilot, output=fresh)
        self.assertEqual(rr.output_root(cfg)[2], fresh)
        for path in [bank, pilot, link]:
            with self.assertRaises(ValueError):
                rr.output_root(dict(cfg, output=path))

    def test_source_manifest_rejects_changes(self):
        source = self.directory / "source"
        manifest = self.directory / "manifest"
        rr.write(source, "data")
        rr.write(manifest, {"source": rr.sha(source)})
        pin = rr.sha(manifest)
        rr.fileset(self.directory, "manifest", pin)
        source.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            rr.fileset(self.directory, "manifest", pin)
        with self.assertRaises(FileExistsError):
            rr.write(source, "replacement")

    def test_duplicate_ids_and_raw_line_hash(self):
        f = self.directory / "cases"
        line = b'{"id": "example"}'
        rr.write(f, line + b"\n")
        self.assertEqual(rr.rows(f)[1]["example"], rr.digest(line))
        f.write_bytes((line + b"\n") * 2)
        with self.assertRaises(ValueError):
            rr.rows(f)

    def test_views_refuse_leaks_or_dropped_clarification(self):
        r = dict(
            id="example",
            student=dict(files={}),
            gold=dict(ready=False, questions=["?"]),
            reference_code={},
        )
        view = dict(
            id=r["id"],
            input=r["student"],
            target=dict(status="needs_clarification", files={}, questions=["?"]),
        )
        rr.validate_view(r, rr.TASKS[1], view)
        for mutation in [
            dict(input=dict(blueprint=r["gold"])),
            dict(target=dict(status="ready", files={})),
            dict(target=dict(view["target"], questions=[])),
        ]:
            with self.assertRaises(ValueError):
                rr.validate_view(r, rr.TASKS[1], dict(view, **mutation))

    def test_unapproved_native_context(self):
        log = dict(
            profile={},
            proof={
                "base": dict(
                    file="main.tf", sha256=rr.digest(""), status="PASS", commands=[]
                )
            },
        )
        for d in ["dataset/metadata/native", "native-v2"]:
            rr.write(self.directory / d / "1.json", log)
        rr.write(self.directory / "dataset/code/one/main.tf", "")
        r = dict(
            id="one",
            format="terraform",
            implementation_plan=dict(native="metadata/native/1.json#base"),
        )
        for profile in [{"hashes": {"terraform": "other"}}, {}]:
            with self.assertRaises(ValueError):
                rr.audit_proof(profile, self.directory, r, {})
        rr.write(self.directory / "dataset/code/one/extra.tf", "")
        with self.assertRaises(ValueError):
            rr.audit_proof({}, self.directory, r, {})

    def test_diff_replay_without_terminal_lf(self):
        raw = self.directory / "provenance/example/main.tf"
        rr.write(raw, "a\nb")
        record = dict(
            format="terraform",
            source="example",
            student={"files": {}},
            reference_code={"main.tf": "a\nb\nc\n"},
        )
        fix = dict(
            id="k", review_stage="pilot", issue={"path": "/source_alignment/diff"}
        )
        self.assertEqual(rr.diff_suggestions(self.directory, {"k": record}, [fix]), 1)
        self.assertEqual(raw.read_bytes(), b"a\nb")
        self.assertIn(
            "No newline at end of file",
            (self.directory / "metadata/proposed-lineage-diffs.jsonl").read_text(),
        )


if __name__ == "__main__":
    unittest.main()
