import re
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
        self.store = RunStore(getattr(self, "database", tmp.name + "/runs"))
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

    def test_set_and_clear_name_tag(self):
        for version, value, label in [(2, "magi-db", "MAGI DB"), (3, "", "Amazon EC2")]:
            self.body.update(version=version, changes={"tag_" + SERVER: value})
            self.request("apply", token=self.request()["token"], confirmed=True)
            files = self.store.get(self.id)["files"]
            self.assertIn(f'value="{label}"', files["architecture.drawio"])
            self.assertEqual(bool(value), "magi-db" in files["main.tf"])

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
        self.end = "Sơ đồ và code đã cập nhật theo, qua đủ N mục kiểm tra. Trên AWS chưa có gì thay đổi."

        def note():
            return re.sub(r"[1-9]\d* mục", "N mục", self.store.get(self.id)["messages"][-1]["text"])

        self.request("apply", token=self.request(language="vi")["token"], language="vi", confirmed=True)
        self.assertEqual(note(), "Mình đã lưu thay đổi cho Amazon EC2:\n\n- Cỡ máy chủ: t3.micro → **t3.small**\n\n" + self.end + " Giá có thể đổi theo, bạn ngó lại tab Chi phí tháng nhé.")
        self.body.update(version=3, scope=BUCKET, changes={"s3": True}, language="vi")
        self.request("apply", token=self.request()["token"])
        self.assertEqual(note(), "Mình đã lưu thay đổi cho Amazon S3:\n\n- Thêm Amazon S3\n\n" + self.end + " Giá có thể đổi theo, bạn ngó lại tab Chi phí tháng nhé.")
        self.body.update(version=4, scope="aws_vpc.app", changes={"append": True}, language="en")
        added = self.store.get(self.id)
        scope = edit(self.engine, self.id, {"action": "schema"})["fields"]["append"]["node"]
        self.request("apply", scope=scope, token=self.request(scope=scope)["token"])
        self.assertRegex(self.store.get(self.id)["messages"][-1]["text"], r"(?s)^Saved your changes.*- Added Network segment \(subnet\)\n\n.*Nothing changed on AWS\.$")
        self.body.update(version=5, changes={}, undo=True, language="vi")
        self.request("apply", token=self.request()["token"])
        self.assertEqual(note(), "Mình đã trả lại như trước:\n\n- Xoá subnet\n\n" + self.end)
        self.assertEqual(self.store.get(self.id)["requirements"]["spec"], added["requirements"]["spec"])


class WebsiteEditTests(unittest.TestCase):
    text = "Create a server to run a company website t3.micro in Singapore"
    request = EditTests.request

    def generate(self, size="micro", delivery="prepare", **options):
        answers = [dict(question_id="website_" + k, value=v) for k, v in dict(delivery=delivery, **options).items()]
        return self.engine.workflow.run(self.text.replace("micro", size), answers, lambda *_: None)["files"]

    def setUp(self):
        import json
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = RunStore(getattr(self, "database", tmp.name + "/runs"))
        self.engine = SimpleNamespace(store=self.store, workflow=Workflow())
        self.id = self.store.create(self.text, None)[0]["run_id"]
        files = self.generate()
        self.store.update(self.id, 1, dict(status="SUCCEEDED", files=files,
                          requirements=json.loads(files["requirements.json"])))
        self.body = dict(language="en", version=2, scope=SERVER, changes={"instance_type": "t3.small"})

    def test_web_cancel_parity_stale_and_undo(self):
        original = self.store.get(self.id)
        preview = self.request()
        self.assertEqual(preview["quotes"], ["t3.micro"])
        self.assertFalse(preview["public"])
        self.assertEqual(self.store.get(self.id), original)
        self.request("apply", token=preview["token"], confirmed=True)
        self.assertEqual(self.store.get(self.id)["files"], self.generate("small"))
        with self.assertRaises(RequestError) as stale:
            self.request()
        self.assertEqual(stale.exception.status, 409)
        self.body.update(version=3, changes={}, undo=True)
        self.request("apply", token=self.request()["token"])
        self.assertEqual(self.store.get(self.id)["files"], original["files"])

    def test_web_container(self):
        self.body.update(changes=dict(delivery="container", image="nginx:stable", port=8080))
        preview = self.request()
        self.assertFalse(preview["public"])
        self.assertFalse(preview["quotes"])
        self.request("apply", token=preview["token"])
        self.assertEqual(self.store.get(self.id)["files"],
                         self.generate(delivery="container", image="nginx:stable", port="8080"))

    def test_web_source(self):
        self.body.update(scope="aws_security_group.app", changes=dict(http_source="203.0.113.0/24"))
        preview = self.request()
        self.assertFalse(preview["public"])
        self.assertIn(SERVER, preview["effects"])
        self.request("apply", token=preview["token"])
        self.body.update(version=3)
        self.assertTrue(self.request(changes=dict(http_source="203.0.112.0/23"))["public"])
        self.body.update(changes={}, undo=True, evidence="không public")
        preview = self.request()
        self.assertEqual(preview["quotes"], ["không public"])
        self.assertTrue(preview["public"])
        with self.assertRaises(RequestError):
            self.request("apply", token=preview["token"], confirmed=True)

    def test_web_fields(self):
        for changes in [dict(disk_size=True), dict(disk_size=19), dict(http_source="1.2.3.4/24"),
                        dict(image="bad"), dict(delivery="container", image="nginx;id", port=80),
                        dict(delivery="container", image="nginx", port=65536), dict(tcp_port=22)]:
            with self.assertRaises(RequestError, msg=changes):
                self.request(changes=changes)
        self.assertTrue(self.request(changes=dict(application="Shop"))["valid"])
        self.assertIn(VPC, self.request(changes=dict(region="ap-northeast-1"))["effects"])
        result = self.request(changes=dict(disk_size=40, http_source="10.0.0.0/8"))
        self.assertEqual(result["outside"], ["http_source"])
        self.assertIn("volume_size = 40", result["sources"][1]["main.tf"])
        with self.assertRaises(RequestError):
            self.request("apply", changes=result["changes"], token=result["token"])

    def test_web_verify_rejects_wrong_disk_and_source(self):
        from iac_agent.websites.terraform import render, verify
        spec = dict(self.store.get(self.id)["requirements"]["spec"], disk_size=50, http_source="192.0.2.0/24")
        source = render(spec)
        for actual, wrong, check in [("volume_size = 50", "volume_size = 20", "web.instance"),
                                      ("192.0.2.0/24", "0.0.0.0/0", "web.http_only")]:
            _, checks = verify(source.replace(actual, wrong), spec)
            self.assertEqual([c["id"] for c in checks if c["status"] == "FAIL"], [check])
