"""Bounded catalog edits. Preview and apply always rebuild from the accepted spec."""

from copy import deepcopy
import hmac
import json
import re
import secrets

from . import catalog, isolated_edits
from .edits_common import SERVER, invalid, wide_open
from .isolated_edits import BUCKET, VPC
from .websites import edits as web_edits, static
from .conversation import conversation
from .contracts import RequestError
from .providers import AgentError
from .workflow import Workflow

_PREVIEW_KEY = secrets.token_bytes(32)
PACKAGES = {("static", static.VERSION): static, (None, isolated_edits.VERSION): isolated_edits,
            ("web_server", web_edits.VERSION): web_edits}


NAMES = {
    "default_page": "trang mặc định",
    "disk_size": "dung lượng đĩa (GiB)", "http_source": "nguồn HTTP", "application": "tên ứng dụng",
    "delivery": "cách cài đặt", "image": "gói Docker", "port": "cổng trong Docker",
    "instance_type": "cỡ máy chủ", "versioning": "giữ bản cũ của tệp", "bucket_name": "tên bucket",
    "vpc_cidr": "dải địa chỉ mạng", "region": "Region", "s3": "Amazon S3", "ec2": "Amazon EC2",
    "append": "subnet", "drop": "subnet", "rule": "quy tắc kết nối đến (TCP)",
    "tcp_port": "cổng TCP", "tcp_source": "địa chỉ nguồn", "subnet": "dải địa chỉ của subnet",
}


PARTS = {"aws_instance": "Amazon EC2", "aws_s3_bucket": "Amazon S3", "aws_vpc": "Amazon VPC", "aws_subnet": "Subnet",
         "aws_security_group": "Security group", "aws_cloudfront_distribution": "Amazon CloudFront",
         "aws_route_table": "Route table", "aws_internet_gateway": "Internet gateway"}


def describe(schema, changes, vi, undo, scope="", checks=0):
    """Chat summary in the same words as the form: what changed, from which value, and what to look at next."""
    def show(key, value):
        if type(value) is bool:
            return ("bật" if value else "tắt") if vi else ("on" if value else "off")
        if key == "delivery":
            return ("cài sau" if vi else "prepare only") if value == "prepare" else "Docker"
        if value == catalog.BUCKET_PREFIX:
            return "tự động" if vi else "automatic"
        if key == "region":
            return f"{catalog.REGIONS[value]} ({value})"
        if value == "0.0.0.0/0":
            return ("mọi người" if vi else "everyone") + " (0.0.0.0/0)"
        return str(value) if value not in ("", 0, None) else ("chưa đặt" if vi else "not set")

    rows = []
    for key, value in changes.items():
        field = schema.get(key)
        if key.startswith("tag_"):
            label = "Thẻ Name" if vi else "Name tag"
        else:
            label = NAMES[key.rstrip("0123456789") if key not in ("s3", "ec2") else key] if vi else field["label"] if field else key
        if field is None or field.get("component"):
            rows.append((("Thêm " if value else "Xoá ") if vi else ("Added " if value else "Removed ")) + label)
        else:
            rows.append(f"{label[0].upper() + label[1:]}: {show(key, field['value'])} → **{show(key, value)}**")
    part = PARTS.get(scope.split(".")[0])
    where = "" if not part or all(schema.get(key, {}).get("node") == "*" for key in changes) else (" cho " if vi else " to ") + part
    if undo:
        head = "Mình đã trả lại như trước" if vi else "Undid the last change"
    else:
        head = "Mình đã lưu thay đổi" + where if vi else "Saved your changes" + where
    end = (f"Sơ đồ và code đã cập nhật theo, qua đủ {checks} mục kiểm tra. Trên AWS chưa có gì thay đổi." if vi else
           f"The diagram and code are updated and passed {checks} checks. Nothing changed on AWS.")
    if changes.keys() & {"instance_type", "disk_size", "region", "ec2", "s3"}:
        end += " Giá có thể đổi theo, bạn ngó lại tab Chi phí tháng nhé." if vi else " The price may differ. See Monthly cost."
    return head + ":\n\n" + "\n".join("- " + row for row in rows) + "\n\n" + end


def intent(run, schema, changes):
    """Quote only matching evidence, never infer intent from a default."""
    quotes = []
    for key in changes:
        old = schema[key]["value"]
        if key in ("port", "image") and not old:
            continue
        if key == "http_source":
            pattern = re.escape(old)
            if wide_open(changes[key]):
                pattern += r"|không public|không công khai|no public access|not public|no inbound|không inbound|no ingress"
            elif old == "0.0.0.0/0":
                pattern += r"|public HTTP|public website|web công khai"
        elif key == "delivery":
            pattern = r"prepare|chuẩn bị" if old == "prepare" else r"container|Docker image"
        elif key == "disk_size":
            pattern = rf"{old}\s*(?:GiB|GB)"
        elif key == "tcp_source" and wide_open(changes[key]):
            pattern = r"không public|không công khai|no public access|not public|no inbound|không inbound|no ingress"
        elif key in ("tcp_source", "tcp_port") and not schema["rule"]["value"]:
            continue
        elif key == "rule" and changes[key]:
            pattern = r"no inbound|không inbound|no ingress"
        elif schema[key].get("component"):
            if key not in ("s3", "ec2") or not old:
                continue
            pattern = key
        elif key == "versioning":
            pattern = (r"(?:bật |with |enable )versioning" if old else
                       r"(?:tắt |without |disable |no )versioning")
        elif key == "region":
            pattern = re.escape(old) + "|" + re.escape(catalog.REGIONS[old])
        else:
            pattern = re.escape(str(old))
        for turn in reversed(conversation(run)):
            if turn["role"] != "user":
                continue
            match = re.search(r"(?<![\w.])(?:" + pattern + r")(?!\w)", turn["text"], re.I)
            if match:
                quotes.append(match.group())
                break
    return list(dict.fromkeys(quotes))


def edit(service, run_id, body):
    run = service.store.get(run_id)
    req = run.get("requirements") or {}
    package = PACKAGES.get((req.get("profile"), req.get("catalog_version")))
    if run["status"] != "SUCCEEDED" or not package:
        if body != {"action": "schema"}:
            invalid()
        return {"fields": {}}
    old = req["spec"]
    schema = package.fields(old)
    for address in json.loads(run["files"]["graph.json"])["nodes"]:
        node = address["id"]
        if package is not static and node.startswith("aws_"):
            key = "tag_" + node
            schema[key] = dict(node=node, label="Name tag", default="", value=old.get(key, ""), limit=128)
    if body == {"action": "schema"}:
        return dict(fields=schema, version=run["run_version"], undo="previous_requirements" in run)
    action = body.get("action")
    changes = body.get("changes")
    if (body.keys() - {"action", "version", "changes", "language", "confirmed", "scope", "token", "undo", "public", "evidence"}
            or action not in ("preview", "apply") or type(body.get("version")) is not int
            or not isinstance(changes, dict) or body.get("language") not in ("vi", "en")):
        invalid()
    if (not isinstance(body.get("scope"), str) or len(body["scope"]) > 100
            or not isinstance(body.get("evidence", ""), str)):
        invalid()
    if run["run_version"] != body["version"]:
        raise RequestError(409, "STALE_CONVERSATION", "Reload the current version.")
    spec = deepcopy(old)
    undo = body.get("undo") is True
    scope = body.get("scope")
    if undo:
        if changes or "previous_requirements" not in run:
            invalid()
        spec = run["previous_requirements"]["spec"]
        changes = {k: f["value"] for k, f in package.fields(spec).items() if k in schema and f["value"] != schema[k]["value"]}
    else:
        if not changes or changes.keys() - schema.keys():
            invalid()
        for key, value in changes.items():
            field = schema[key]
            if (type(value) is not type(field["value"])
                    or ("limit" in field and len(value) > field["limit"])
                    or ("min" in field and not field["min"] <= value <= field["max"])
                    or ("options" in field and value not in field["options"])):
                invalid()
        regular = {}
        for key, value in changes.items():
            if not key.startswith("tag_"):
                regular[key] = value
            elif not value:
                spec.pop(key, None)
            elif re.fullmatch(r"[\w .+@/-]+", value) and value.strip():
                spec[key] = value
            else:
                invalid()
        dependency = package.patch(spec, schema, regular)
        if dependency:
            if action == "apply":
                invalid()
            return dict(valid=False, error="dependency", effects=[dependency], affected=[scope, dependency],
                        changes=changes, outside=[], quotes=[])
        if scope not in [f["node"] for k, f in schema.items() if f["node"] != "*" and (k in changes or not f.get("component") or f["value"])]:
            invalid()
    if spec == old:
        invalid()
    changes = {k: v for k, v in changes.items() if v != schema[k]["value"]}
    # Include implicit changes (e.g. removing EC2 also removes its security group).
    changed = {k for k in old.keys() | spec.keys() if old.get(k) != spec.get(k)}
    preview = package.effects(old, spec, schema, changes, changed, undo)
    if undo:
        scope = next((schema[k]["node"] for k in changes if schema[k]["node"] != "*"), "")
    preview["effects"] = [node for node in preview["affected"] if node != scope]
    preview["outside"] = [k for k in changes if schema[k]["node"] not in ("*", scope) and not undo]
    evidence = body.get("evidence")
    history = run if evidence is None else {"messages": [{"role": "user", "text": evidence}]}
    evidence_changes = dict(changes)
    if preview["public"] and "tcp_source" in schema:
        evidence_changes["tcp_source"] = spec["tcp_source"]
    preview["quotes"] = intent(history, schema, evidence_changes)
    try:
        if preview.get("error"):
            raise ValueError
        tags = {k: v for k, v in spec.items() if k.startswith("tag_")}
        updated = run["previous_requirements"] if undo else package.requirements(
            {k: v for k, v in spec.items() if k not in tags}, req, changed)
        updated["spec"].update(tags)
        if updated["spec"] != spec:
            raise ValueError
    except (ValueError, AgentError):
        if action == "apply":
            invalid()
        return dict(preview, error=preview.get("error", "bucket" if "bucket_name" in changes else "network"))
    workflow = Workflow(terraform=service.workflow.terraform, validation=service.workflow.validation)
    result = workflow.run("", [], lambda *_: None, frozen=updated)
    preview["checks"] = [{"id": c["id"], "status": c["status"]} for c in result["report"]["checks"]]
    if result["status"] == "SUCCEEDED":
        preview["valid"] = any(run["files"][key] != result["files"][key] for key in ("main.tf", "design.json"))
        before, after = run["files"], result["files"]
        preview["changed_files"] = sorted(name for name in before.keys() | after.keys()
                                          if before.get(name) != after.get(name))
    payload = json.dumps([run_id, run["run_version"], scope, undo, evidence, updated, preview,
                          result["report"].get("candidate_sha256")], sort_keys=True)
    token = hmac.digest(_PREVIEW_KEY, payload.encode(), "sha256").hex()
    if action == "preview":
        if preview["valid"]:
            names = ("graph.json", "manifest.json", "main.tf", "design.json", "template.yaml", "cfn-lint.json")
            preview.update(token=token, sources=[{k: files[k] for k in names if k in files} for files in (before, after)])
        return preview
    if (not preview["valid"] or body.get("token") != token
            or preview["public"] and body.get("public") is not True
            or (preview["quotes"] or preview["outside"]) and body.get("confirmed") is not True):
        invalid()
    note = describe(schema, changes, body["language"] == "vi", undo, scope,
                    sum(item["status"] == "PASS" for item in preview["checks"]))
    return service.store.apply_edit(run_id, body["version"], updated, result,
                                    dict(role="assistant", kind="text", text=note, language=body["language"]))
