import unittest
from copy import deepcopy

from g02_export import check_contexts
from g04_native import context


class Separation(unittest.TestCase):
    def test_context_identity_not_reviewer_alias(self):
        creator = dict(creator_runtime=dict(context_id="creator", source="event"))
        def reviewer(cid, alias):
            return dict(reviewer=alias, reviewer_runtime=dict(context_id=cid, source="event"))
        first = reviewer("initial", "A")
        check_contexts(creator, first, reviewer("final", "B"))
        for cid in ("initial", "creator", ""):
            with self.assertRaises(AssertionError):
                check_contexts(creator, first, reviewer(cid, "B"))
        first["reviewer_runtime"]["known_g02_vm_context_ids"] = ["old"]
        with self.assertRaises(AssertionError):
            check_contexts({}, first, reviewer("old", "B"))

    def test_terraform_pair_context(self):
        pair = [dict(source="tf-example", id=lang, language=lang, files={"main.tf": "code"},
                     plan={"bindings": {"aws": "caller"}}, alignment={"bindings": {"aws": "caller"}},
                     gold={"ready": True, "output_format": "terraform"}, student={"answer": lang},
                     source_sha256="seed", parent_record_sha256=lang + "-parent") for lang in ("en", "vi")]
        original = context(pair, {})
        for key in ("parent_record_sha256", "gold", "student"):
            modified = deepcopy(pair)
            if key == "parent_record_sha256":
                modified[1][key] = "different"
            else:
                modified[1][key]["region"] = "changed"
            self.assertNotEqual(original, context(modified, {}))
        for key in ("files", "alignment", "plan"):
            modified = deepcopy(pair)
            modified[1][key] = {}
            with self.assertRaises((AssertionError, KeyError)):
                context(modified, {})
        self.assertNotEqual(original, context(pair, {"runner": "different"}))
