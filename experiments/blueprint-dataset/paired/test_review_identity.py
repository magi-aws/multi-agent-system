import unittest
from unittest.mock import patch

import d01_review as review


class ReviewerIdentity(unittest.TestCase):
    def submit(self, *, details=None, model=None):
        seed = {"id": "source"}
        row = dict(id="case", source="source", revision=1,
            source_sha256=review.sha(review.encode(seed)), files={},
            student={"conversation": [{"role": "user", "content": "Choose the port"}], "files": {}},
            gold={"intent": "create", "ready": False},
            views={task: {"input": {}, "target": {"files": {}}} for task in review.TASKS})
        notes = {"case": dict(grounding="The visible request asks for an unresolved port.",
            alignment="The source is lineage only; no hidden code is supplied.",
            state="The unresolved port must block generation in every writer view.",
            issues=["The supplied target incorrectly claims readiness."],
            views={task: ["FAIL", "The unresolved input was incorrectly treated as ready."] for task in review.TASKS})}
        written = []
        with patch.object(review, "load", return_value=[row]), \
                patch.object(review, "lines", return_value=[seed]), \
                patch.object(review, "write_lines", side_effect=lambda path, rows: written.extend(rows)):
            review.submit("first", "test", "pin", "controller", notes, model_label=model, runtime_context=details)
        return written[0]

    def test_controller_identity_cannot_override_a_failed_verdict(self):
        actual = dict(context_id="controller-context", source="controller session", verdict="PASS")
        result = self.submit(details=actual, model="Controller revision unreported")
        self.assertEqual(result["model"], "Controller revision unreported")
        self.assertEqual(result["reviewer_runtime"], actual)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertFalse(result["human_review"])

    def test_legacy_serializer_does_not_invent_runtime_identity(self):
        result = self.submit()
        self.assertNotIn("reviewer_runtime", result)
        self.assertEqual(result["model"], "Codex session default, high reasoning")

    def test_incomplete_runtime_claim_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.submit(details={"source": "unproven"})


if __name__ == "__main__":
    unittest.main()
