import unittest

from pending_writer import Writer, literal


def blueprint(resources):
    return {"intent": "create", "cloud": "aws", "output_format": "terraform",
        "ready": True, "region": None, "resources": resources, "observed_resources": [],
        "questions": [], "conflicts": [], "proposals": [], "constraints": {}}


def instance(**extra):
    return {"id": "server", "type": "ec2.instance", "operation": "create", "depends_on": [],
        "properties": {"count": 1, "image_id": "ami-example", "instance_type": "t2.micro", **extra}}


class PendingWriterTest(unittest.TestCase):
    def test_literal_cannot_become_hcl_expression(self):
        self.assertEqual(literal('${var.hidden} %{ if true }'), '"$${var.hidden} %%{ if true }"')

    def test_unknown_requirement_is_rejected_not_dropped(self):
        with self.assertRaises(ValueError):
            Writer(blueprint([instance(unhandled_disk_policy="preserve")])).build()
        gold = blueprint([instance()])
        gold["constraints"]["keep_existing_routes"] = True
        with self.assertRaises(ValueError):
            Writer(gold).build()

    def test_blocked_case_cannot_acquire_code(self):
        gold = blueprint([instance()])
        gold.update(ready=False, questions=[{"blocking": True}])
        with self.assertRaises(ValueError):
            Writer(gold).build()

    def test_symbolic_inputs_remain_required_without_defaults(self):
        code, plan = Writer(blueprint([instance(image_id={"parameter": "image", "type": "string"})])).build()
        self.assertIn('type = string', code)
        self.assertIn('ami = var.image', code)
        self.assertNotIn('default =', code)
        self.assertIsNone(plan['bindings']['region'])
        self.assertFalse(plan['training_ready'])
        self.assertEqual(plan['semantic_review'], 'PENDING')

    def test_additional_dependency_is_not_silently_lost(self):
        first = instance()
        second = instance()
        second.update(id="other", depends_on=["server"])
        with self.assertRaises(ValueError):
            Writer(blueprint([first, second])).build()


if __name__ == "__main__":
    unittest.main()
