import tempfile
import unittest
from types import SimpleNamespace

from iac_agent.edits import edit, SERVER, VPC, BUCKET, RequestError
from iac_agent.repository import RunStore
from iac_agent.workflow import Workflow


class EditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = RunStore(tmp.name + "/runs")
        self.engine = SimpleNamespace(store=self.store, workflow=Workflow())
        self.text = "Create isolated EC2 t3.micro in Singapore, VPC 10.42.0.0/16, subnet 10.42.1.0/24, no inbound, no NAT."
        self.id = self.store.create(self.text, None)[0]["run_id"]
        result = self.generate(self.text)
        self.store.update(self.id, 1, result)
        self.body = dict(language="en", version=2, scope=SERVER, changes={"instance_type": "t3.small"})

    def generate(self, text):
        import json
        result = self.engine.workflow.run(text, [], lambda *_: None)
        result["requirements"] = json.loads(result["files"]["requirements.json"])
        return result

    def request(self, action="preview", **args):
        return edit(self.engine, self.id, {**self.body, "action": action, **args})

    def test_cancel_intent_and_chat_parity(self):
        original = self.store.get(self.id)
        preview = self.request()
        self.assertEqual(preview["effects"], [])
        self.assertEqual(preview["quotes"], ["t3.micro"])
        self.assertEqual(self.store.get(self.id), original)
        with self.assertRaises(RequestError):
            self.request("apply", token=preview["token"])
        self.request("apply", token=preview["token"], confirmed=True)
        expected = self.generate(self.text.replace("micro", "small"))
        self.assertEqual(self.store.get(self.id)["files"], expected["files"])
        with self.assertRaises(RequestError) as stale:
            self.request("apply", token=preview["token"], confirmed=True)
        self.assertEqual(stale.exception.status, 409)
        self.body.update(version=3, changes={}, undo=True)
        self.request("apply", token=self.request()["token"])
        restored = self.store.get(self.id)
        self.assertEqual(restored["run_version"], 4)
        self.assertEqual(restored["files"]["main.tf"], original["files"]["main.tf"])

    def test_subnet_dependency(self):
        self.body.update(scope=VPC, changes={"vpc_cidr": "10.50.0.0/16"})
        result = self.request()
        self.assertFalse(result["valid"])
        self.assertIn("aws_subnet.isolated_1", result["effects"])
        with self.assertRaises(RequestError):
            self.request("apply")

    def test_scope_and_preview_required(self):
        with self.assertRaises(RequestError):
            self.request(scope=BUCKET)
        with self.assertRaises(RequestError):
            self.request("apply", confirmed=True)

    def test_default_is_not_intent(self):
        self.body.update(scope=VPC, changes={"subnet0": "10.42.2.0/24"})
        from iac_agent.edits import intent
        self.assertFalse(intent({"messages": [{"role": "user", "text": "Create isolated EC2"}]},
                                {"instance_type": {"value": "t3.micro"}}, ["instance_type"]))

    def test_port_and_component_guards(self):
        self.body.update(scope="aws_security_group.app", changes={"rule": True, "tcp_source": "0.0.0.0/0"})
        result = self.request()
        self.assertTrue(result["valid"], result.get("checks"))
        self.assertTrue(result["public"])
        with self.assertRaises(RequestError):
            self.request("apply", token=result["token"], confirmed=True)
        self.request("apply", token=result["token"], confirmed=True, public=True)
        self.body.update(version=3, scope=BUCKET, changes={"s3": True})
        self.request("apply", token=self.request()["token"])
        self.assertTrue(self.store.get(self.id)["requirements"]["spec"]["s3"])
        self.body.update(version=4, scope="aws_subnet.isolated_1", changes={"drop0": False})
        self.assertEqual(self.request()["error"], "dependency")

    def test_public_intent_and_port_limits(self):
        self.body.update(scope="aws_security_group.app", evidence="không public")
        for port in (0, 65536, True):
            with self.assertRaises(RequestError):
                self.request(changes={"rule": True, "tcp_port": port})
        with self.assertRaises(RequestError):
            self.request(changes={"tcp_port": 443})
        preview = self.request(changes={"rule": True, "tcp_source": "0.0.0.0/0"})
        self.assertEqual(preview["quotes"], ["không public"])
        self.assertTrue(preview["public"])

    def test_region_affects_all_components_and_undo_restores_files(self):
        original = self.store.get(self.id)
        self.body.update(changes={"region": "ap-northeast-1"})
        preview = self.request()
        self.assertIn(VPC, preview["effects"])
        self.assertTrue(preview["replacement"])
        self.request("apply", token=preview["token"], confirmed=True)
        self.body.update(version=3, changes={}, undo=True)
        self.request("apply", token=self.request()["token"])
        restored = self.store.get(self.id)
        for name in ("graph.json", "main.tf", "architecture.drawio"):
            self.assertEqual(restored["files"][name], original["files"][name])

    def test_unselected_proposal(self):
        result = self.request(scope=VPC)
        self.assertEqual(result["outside"], ["instance_type"])
        self.assertIn(SERVER, result["effects"])

    def test_wide_public_ranges_need_the_same_confirmation(self):
        self.body.update(scope="aws_security_group.app", evidence="không public")
        for source, public in (("0.0.0.0/1", True), ("128.0.0.0/1", True), ("203.0.0.0/8", True),
                               ("203.0.113.0/24", False), ("10.0.0.0/8", False)):
            preview = self.request(changes={"rule": True, "tcp_source": source})
            self.assertTrue(preview["valid"])
            self.assertEqual((public, ["không public"] if public else []), (preview["public"], preview["quotes"]), source)

    def test_chat_note_uses_plain_words(self):
        self.request("apply", token=self.request(language="vi")["token"], language="vi", confirmed=True)
        self.assertEqual(self.store.get(self.id)["messages"][-1]["text"], "Đã áp dụng — cỡ máy chủ: t3.small.")
        self.body.update(version=3, scope=BUCKET, changes={"s3": True}, language="vi")
        self.request("apply", token=self.request()["token"])
        self.assertEqual(self.store.get(self.id)["messages"][-1]["text"], "Đã áp dụng — thêm kho tệp (S3).")
        self.body.update(version=4, scope="aws_vpc.app", changes={"append": True}, language="en")
        added = self.store.get(self.id)
        scope = edit(self.engine, self.id, {"action": "schema"})["fields"]["append"]["node"]
        self.request("apply", scope=scope, token=self.request(scope=scope)["token"])
        self.assertEqual(self.store.get(self.id)["messages"][-1]["text"], "Applied — added Network segment (subnet).")
        self.body.update(version=5, changes={}, undo=True, language="vi")
        self.request("apply", token=self.request()["token"])
        self.assertEqual(self.store.get(self.id)["messages"][-1]["text"], "Đã hoàn tác — xóa phân đoạn mạng (subnet).")
        self.assertEqual(self.store.get(self.id)["requirements"]["spec"], added["requirements"]["spec"])
