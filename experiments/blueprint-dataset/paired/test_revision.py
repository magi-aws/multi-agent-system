"""Guard repairs against stale snapshots, identity drift and native-proof changes."""

import copy
import unittest

import review_run as u
import revision


class RevisionTests(unittest.TestCase):
    def setUp(self):
        gold = u.bp.empty_blueprint()
        gold["evidence"] = [{"path": "/cloud", "quote": "AWS", "source": "turn:0"}]
        self.record = {
            "id": "case",
            "source": "source",
            "ready": False,
            "gold": gold,
            "implementation_plan": None,
            "reference_code": {},
            "student": {
                "conversation": [
                    {"role": "user", "content": "AWS flag must be boolean"}
                ],
                "files": {},
            },
        }
        self.alignment = {"id": "case", "source": "source", "bindings": {}}

    def instruction(self, patch):
        before = {
            "gold": self.record["gold"],
            "plan": self.record["implementation_plan"],
            "alignment": self.alignment,
        }
        return {
            "reason": ["Preserve the requested type"],
            "before_sha256": u.digest(u.dump(before)),
            "patch": patch,
        }

    def test_repair_does_not_mutate_source_snapshot(self):
        before = copy.deepcopy((self.record, self.alignment))
        change = self.instruction(
            [
                {
                    "op": "add",
                    "path": "/gold/constraints/input_types",
                    "value": {"flag": "boolean"},
                }
            ]
        )
        gold, _, _ = revision.apply_instruction(self.record, self.alignment, change)
        self.assertEqual(gold["constraints"]["input_types"], {"flag": "boolean"})
        self.assertEqual((self.record, self.alignment), before)

    def test_stale_patch_and_identity_change_are_rejected(self):
        cases = [
            self.instruction([]),
            self.instruction(
                [{"op": "replace", "path": "/alignment/id", "value": "other"}]
            ),
            {**self.instruction([]), "before_sha256": "stale"},
        ]
        for change in cases:
            with self.subTest(change=change), self.assertRaises(ValueError):
                revision.apply_instruction(self.record, self.alignment, change)

    def test_repairs_cannot_add_code_or_replace_native_proof(self):
        change = self.instruction(
            [
                {
                    "op": "replace",
                    "path": "/plan",
                    "value": {"native": "invented", "bindings": {}},
                }
            ]
        )
        with self.assertRaises(ValueError):
            revision.apply_instruction(self.record, self.alignment, change)
        self.record["reference_code"] = {"main.tf": "# synthetic fixture"}
        self.record["implementation_plan"] = {
            "native": "original-proof",
            "bindings": {},
        }
        change = self.instruction(
            [{"op": "replace", "path": "/plan/native", "value": "other-proof"}]
        )
        with self.assertRaises(ValueError):
            revision.apply_instruction(self.record, self.alignment, change)


if __name__ == "__main__":
    unittest.main()
