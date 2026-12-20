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

    def test_ami_lookup_is_fully_bound_in_the_plan(self):
        gold = blueprint([instance(image_id={"distribution": "Amazon Linux 2",
            "most_recent": True, "name_pattern": "amzn2-ami-hvm-*-x86_64-gp2",
            "owner": "Amazon", "virtualization_type": "hvm"})])
        gold["region"] = "ap-south-1"
        code, plan = Writer(gold).build()
        self.assertIn('ami = data.aws_ami.server.id', code)
        lookup = plan['bindings']['lookups']['data.aws_ami.server']
        self.assertEqual(lookup['selector'], {'owners': ['amazon'], 'most_recent': True,
            'filters': {'name': 'amzn2-ami-hvm-*-x86_64-gp2', 'virtualization-type': 'hvm'}})
        self.assertEqual(lookup['region'], 'ap-south-1')
        self.assertEqual(lookup['bound_property'], 'image_id')
        self.assertEqual(lookup['owner'], 'server')

    def test_named_and_default_vpc_lookups_have_distinct_plan_selectors(self):
        for props, selector in [({'name': 'existing'}, {'tag:Name': 'existing'}),
                                ({'default': True}, {'default': True})]:
            node = {'id': 'network', 'operation': 'reference', 'type': 'ec2.vpc',
                    'depends_on': [], 'properties': props}
            _, plan = Writer(blueprint([node])).build()
            self.assertEqual(plan['bindings']['lookups']['data.aws_vpc.network']['selector'], selector)


if __name__ == "__main__":
    unittest.main()
