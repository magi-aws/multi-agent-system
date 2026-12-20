"""Offline regressions for joining fresh final reviews with sealed rows."""

import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import final_review as f


class FinalReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tasks = {t: "view" for t in f.TASKS}
        fields = dict(
            input_sha256="input",
            blueprint_sha256="gold",
            attachment_sha256={},
            reference_code_hashes={},
            plan_sha256=None,
            task_view_hashes=self.tasks,
        )
        self.binding = dict(
            id="fixture",
            revision=2,
            record_sha256="row",
            alignment_sha256="alignment",
            **fields,
        )
        self.review = dict(
            record_id="fixture",
            reviewer="/root/worker",
            review_context="worker",
            review_run=f.RUN,
            agent_authored=True,
            human_review=False,
            payload_manifest_sha256="manifest",
            record_revision=2,
            record_line_sha256="row",
            alignment_line_sha256="alignment",
            verdict="PASS",
            issues=[],
            checks=[
                dict(check_id=x["id"], status="PASS") for x in f.u.CHECKLIST["checks"]
            ],
            task_verdicts={t: dict(status="PASS") for t in self.tasks},
            task_availability={t: "AVAILABLE" for t in self.tasks},
            **fields,
        )

    def verify(self, v):
        f.verify_decision(v, self.binding, "worker", "manifest")

    def test_raw_line_hash_preserves_spaces_excludes_lf(self):
        raw = b' {"id":"x"}  '
        p = self.root / "fixture.jsonl"
        p.write_bytes(raw + b"\n")
        self.assertEqual(f.raw_lines(p)[1], {"x": f.digest(raw)})
        for data in [raw + b"\r\n", raw, raw + b"\n" + raw + b"\n"]:
            p.write_bytes(data)
            with self.assertRaises(ValueError):
                f.raw_lines(p)

    def test_stale_hash_or_reviewer_rejected(self):
        self.verify(self.review)
        for field in [
            "record_revision",
            "record_line_sha256",
            "alignment_line_sha256",
            "attachment_sha256",
            "reference_code_hashes",
            "plan_sha256",
            "input_sha256",
            "blueprint_sha256",
            "payload_manifest_sha256",
            "review_run",
            "agent_authored",
            "human_review",
        ]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.verify({**self.review, field: "stale"})

    def test_missing_view_and_inconsistent_verdict_rejected(self):
        for change in ["omit", "pending", "stale", "unavailable", "failed_check"]:
            v = copy.deepcopy(self.review)
            task = f.TASKS[-1]
            if change == "omit":
                del v["task_view_hashes"][task]
            elif change == "pending":
                v["task_verdicts"][task]["status"] = "PENDING"
            elif change == "stale":
                v["task_verdicts"][task]["sha256"] = "stale"
            elif change == "unavailable":
                v["task_availability"][task] = "WITHHELD"
            else:
                v["checks"][0]["status"] = "FAIL"
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.verify(v)

    def test_intake_pass_can_preserve_pending_writer(self):
        for t in f.TASKS[1:]:
            del self.tasks[t]
            self.review["task_availability"][t] = "WITHHELD"
            self.review["task_verdicts"][t]["status"] = "PENDING"
        self.verify(self.review)

    def test_disjoint_coverage(self):
        groups = {w: [w + str(i) for i in range(n)] for w, n in f.WORKERS.items()}
        records = {k: {} for ids in groups.values() for k in ids}
        f.check_assignments(groups, records)
        groups["final_b"][0] = groups["final_a"][0]
        with self.assertRaises(ValueError):
            f.check_assignments(groups, records)

    def test_eof_diff_must_replay_exactly(self):
        patch = "--- a/main.tf\n+++ b/main.tf\n@@ -1 +1 @@\n-foo\n\\ No newline at end of file\n+bar\n"
        f.check_diff(b"foo", b"bar\n", patch, False)
        with self.assertRaises(ValueError):
            f.check_diff(b"foo\n", b"bar\n", patch, False)

    def test_archive_rejects_missing_extra_and_changed_files(self):
        archive = self.root / "review.zip"
        with ZipFile(archive, "w") as z:
            z.writestr(f.PACKET + "/fixture", b"data")
        bindings = {"fixture": f.digest(b"data")}
        f.verify_archive(archive, bindings)
        for wrong in (
            {"fixture": f.digest(b"new")},
            {},
            {**bindings, "extra": "unused"},
        ):
            with self.assertRaises(ValueError):
                f.verify_archive(archive, wrong)


if __name__ == "__main__":
    unittest.main()
