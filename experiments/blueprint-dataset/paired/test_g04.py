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


class FollowupScope(unittest.TestCase):
    def test_only_open_field_changes(self):
        from expansion import bp, checked_delta
        from d01_integrate import digest
        from g04_pilot import validate_transition
        path = "/resources/0/properties/count"
        student = {"files": {}, "file_sources": [], "conversation": [
            dict(source_id="turn:0", role="user", content="Create AWS EC2 t3.small servers with Terraform. Ask how many.")]}
        old = dict(version="magi.aws-blueprint.v1", intent="create", cloud="aws",
                   region=None, output_format="terraform", constraints={}, conflicts=[], proposals=[],
                   resources=[dict(id="web", operation="create", type="ec2.instance", depends_on=[],
                                   properties=dict(count=None, instance_type="t3.small"))],
                   observed_resources=[], ready=False, questions=[dict(path=path, blocking=True, question="How many?")],
                   evidence=[dict(path="/resources/0", source="turn:0", quote="EC2 t3.small servers")])
        p = dict(id="prefix", language="en", source="seed", student=student, gold=old)
        r = dict(id="response", language="en", source="seed", parent_id="prefix",
                 parent_record_sha256=digest(p), parent_input_sha256=digest(student), parent_gold_sha256=digest(old),
                 student=deepcopy(student), gold=deepcopy(old), files={"main.tf": "example"}, plan={"count": 3})
        r["student"]["conversation"].append(dict(role="user", source_id="turn:1", content="Three."))
        g = r["gold"]
        g.update(ready=True, questions=[])
        g["resources"][0]["properties"]["count"] = 3
        g["evidence"].append(dict(path=path, source="turn:1", quote="Three."))
        r["alignment"] = dict(parent_blueprint_delta=checked_delta(old, g))
        validate_transition(p, r)
        r["alignment"]["parent_blueprint_delta"] = []
        with self.assertRaises(AssertionError):
            validate_transition(p, r)
        g["resources"][0]["properties"]["instance_type"] = "t3.large"
        r["alignment"]["parent_blueprint_delta"] = checked_delta(old, g)
        with self.assertRaises(AssertionError):
            validate_transition(p, r)


class Coverage(unittest.TestCase):
    def test_availability_is_not_equality(self):
        from g04_coverage import measure
        result = measure([dict(raw="a", parsed="x"), dict(raw="b", parsed="x")],
                         [dict(id="one", raw="c", parsed="x"), dict(id="two", raw="d", error="invalid")])
        self.assertEqual(result["raw"], dict(local_available=2, external_available=2, compared_pairs=4, equal_pairs=0))
        self.assertEqual(result["parsed"], dict(local_available=2, external_available=1, compared_pairs=2, equal_pairs=2))
        self.assertEqual(result["failed"], ["two"])


class GroupHolds(unittest.TestCase):
    def test_only_program_equivalence_joins(self):
        from g04_groups import reason_for_hold, propagate
        weak = dict(reasons=["comparable", "fields"], request=.8, cross_format=True)
        self.assertEqual(reason_for_hold(weak), "review_cross_format")
        self.assertEqual(reason_for_hold(dict(weak, request=1)), "review_identical_request_shingles")
        for reason in ["raw", "parsed", "intrinsic_normalized"]:
            self.assertEqual(reason_for_hold(dict(weak, reasons=[reason])), "hold_exact_program")
        prior = dict(a="a", b="a", c="c", d="d", e="e")
        self.assertEqual(propagate(prior, [("c","d"), ("b","c")]),
                         dict(a="a", b="a", c="a", d="a", e="e"))
        self.assertEqual(prior["d"], "d")
