"""Bounded catalog edits. Preview and apply always rebuild from the accepted spec."""

from copy import deepcopy
import hmac
import ipaddress
import json
import re
import secrets

from . import catalog
from .conversation import conversation
from .contracts import RequestError
from .providers import AgentError
from .workflow import Workflow

_PREVIEW_KEY = secrets.token_bytes(32)
VPC = "aws_vpc.app"
SERVER = "aws_instance.app"
BUCKET = "aws_s3_bucket.app"
GROUP = "aws_security_group.app"


def subnet(index):
    return f"aws_subnet.isolated_{index + 1}"


def fields(spec):
    result = {}

    def field(key, node, label, default, **limits):
        result[key] = dict(node=node, label=label, default=default, value=spec.get(key), **limits)

    if spec["ec2"]:
        field("instance_type", SERVER, "Server size (instance type)", "t3.micro", options=sorted(catalog.INSTANCE_TYPES, key=lambda x: ("micro", "small", "medium").index(x.split(".")[-1])))
    if spec["s3"]:
        field("versioning", BUCKET, "Keep earlier copies (versioning)", False)
        field("bucket_name", BUCKET, "Storage name (bucket name)", catalog.BUCKET_PREFIX, limit=63)
    if spec["vpc"]:
        field("vpc_cidr", VPC, "Address range (IPv4 CIDR)", "10.42.0.0/16", limit=18)
        for i, cidr in enumerate(spec["subnet_cidrs"]):
            field(f"subnet{i}", subnet(i), "Address range (IPv4 CIDR)", None, limit=18)
            result[f"subnet{i}"]["value"] = cidr
    field("region", "*", "Location (AWS Region)", "ap-southeast-1", options=list(catalog.REGIONS))

    def component(key, node, label, present, default):
        result[key] = dict(node=node, label=label, value=present, default=default, component=True)

    if spec["vpc"]:
        component("s3", BUCKET, "File storage (S3 bucket)", spec["s3"], catalog.BUCKET_PREFIX)
        component("ec2", SERVER, "Virtual server (EC2)", spec["ec2"], "t3.micro")
        networks = list(map(ipaddress.IPv4Network, spec["subnet_cidrs"]))
        if len(networks) < 4:
            network = ipaddress.IPv4Network(spec["vpc_cidr"])
            free = next((str(n) for n in network.subnets(new_prefix=28)
                         if not any(n.overlaps(other) for other in networks)), None)
            if free:
                component("append", subnet(len(networks)), "Network segment (subnet)", False, free)
        for i, cidr in enumerate(spec["subnet_cidrs"]):
            component(f"drop{i}", subnet(i), "Network segment (subnet)", True, cidr)
    if spec["ec2"]:
        component("rule", GROUP, "Inbound TCP rule", "tcp_port" in spec, 443)
        result["tcp_port"] = dict(node=GROUP, label="TCP port", value=spec.get("tcp_port", 443),
                                  default=443, min=1, max=65535)
        result["tcp_source"] = dict(node=GROUP, label="Source (IPv4 CIDR)", limit=18,
                                    value=spec.get("tcp_source", spec["vpc_cidr"]), default=spec["vpc_cidr"])
    return result


PRIVATE = [ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")]


def wide_open(source):
    """Large public ranges are as exposed as 0.0.0.0/0; one office range is not."""
    try:
        network = ipaddress.IPv4Network(source)
    except ValueError:
        return False
    return network.prefixlen < 16 and not any(network.subnet_of(n) for n in PRIVATE)


NAMES = {
    "instance_type": "cỡ máy chủ", "versioning": "giữ bản cũ của tệp", "bucket_name": "tên kho tệp",
    "vpc_cidr": "dải địa chỉ mạng", "region": "khu vực", "s3": "kho tệp (S3)", "ec2": "máy chủ (EC2)",
    "append": "phân đoạn mạng (subnet)", "drop": "phân đoạn mạng (subnet)", "rule": "quy tắc kết nối đến (TCP)",
    "tcp_port": "cổng TCP", "tcp_source": "địa chỉ nguồn", "subnet": "dải địa chỉ của subnet",
}


def describe(schema, changes, vi, undo):
    """Chat note in the same words as the form, never raw field names."""
    parts = []
    for key, value in changes.items():
        field = schema.get(key)
        label = NAMES[key.rstrip("0123456789") if key != "s3" and key != "ec2" else key] if vi else field["label"] if field else key
        if field is None or field.get("component"):
            parts.append((("thêm " if value else "xóa ") if vi else ("added " if value else "removed ")) + label)
        elif type(value) is bool:
            parts.append(f"{label}: " + (("bật" if value else "tắt") if vi else ("on" if value else "off")))
        else:
            if value == catalog.BUCKET_PREFIX:
                value = "tự động" if vi else "automatic"
            parts.append(f"{label}: {value}")
    head = ("Đã hoàn tác" if undo else "Đã áp dụng") if vi else ("Undone" if undo else "Applied")
    return head + " — " + "; ".join(parts) + "."


def invalid():
    raise RequestError(400, "INVALID_EDIT", "Check the configuration values.")


def patch(spec, schema, changes):
    if not changes or changes.keys() - schema.keys():
        invalid()
    if changes.keys() & {"tcp_port", "tcp_source"} and "tcp_port" not in spec and changes.get("rule") is not True:
        invalid()
    for key, value in changes.items():
        field = schema[key]
        if (type(value) is not type(field["value"])
                or ("limit" in field and len(value) > field["limit"])
                or ("min" in field and not field["min"] <= value <= field["max"])
                or ("options" in field and value not in field["options"])):
            invalid()
        if field.get("component") and value == field["value"]:
            invalid()
        if key == "s3":
            spec.update(s3=value, bucket_name=field["default"] if value else None, versioning=False)
        elif key == "ec2":
            spec.update(ec2=value, instance_type=field["default"] if value else None,
                        ami="variable" if value else None, ec2_subnet_index=0 if value else None)
            if not value:
                spec.pop("tcp_port", None)
                spec.pop("tcp_source", None)
        elif key == "append":
            spec["subnet_cidrs"].append(field["default"])
        elif key.startswith("drop"):
            i = int(key[-1])
            if len(spec["subnet_cidrs"]) == 1 or spec["ec2_subnet_index"] == i:
                return False
            spec["subnet_cidrs"].pop(i)
            if spec["ec2"] and spec["ec2_subnet_index"] > i:
                spec["ec2_subnet_index"] -= 1
        elif key == "rule":
            if value:
                spec.setdefault("tcp_port", schema["tcp_port"]["default"])
                spec.setdefault("tcp_source", schema["tcp_source"]["default"])
            else:
                spec.pop("tcp_port", None)
                spec.pop("tcp_source", None)
        elif key.startswith("subnet"):
            spec["subnet_cidrs"][int(key[-1])] = value
        else:
            spec[key] = value
    return True


def requirements(spec, previous, changed):
    facts = {k: v for k, v in spec.items() if v is not None and k != "ec2_subnet_index"}
    if spec["ec2"]:
        facts.update(access="isolated", ec2_subnet_cidr=spec["subnet_cidrs"][spec["ec2_subnet_index"]])
    if facts.get("bucket_name") == catalog.BUCKET_PREFIX:
        del facts["bucket_name"]
    accepted, questions, assumptions = catalog.ready(facts, [])
    if questions:
        raise ValueError
    # Preserve provenance for unchanged values, including automatic N1 choices.
    if changed & {"ec2", "subnet_cidrs", "ec2_subnet_index"}:
        changed.update({"access", "ec2_subnet_cidr"})
    for key in facts.keys() - changed:
        if key not in previous["facts"]:
            del facts[key]
    for key, value in previous["facts"].items():
        if key not in changed:
            facts[key] = value
    for assumption in previous["assumptions"]:
        if assumption["field"] not in changed and assumption not in assumptions:
            assumptions.append(assumption)
    return dict(catalog_version=catalog.CATALOG_VERSION, facts=facts, spec=accepted,
                assumptions=assumptions, dod=catalog.compile_dod(accepted))


def intent(run, schema, changes):
    """Quote only matching evidence, never infer intent from a default."""
    quotes = []
    for key in changes:
        old = schema[key]["value"]
        if key == "tcp_source" and wide_open(changes[key]):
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
    if run["status"] != "SUCCEEDED" or req.get("catalog_version") != catalog.CATALOG_VERSION or req.get("profile"):
        if body != {"action": "schema"}:
            invalid()
        return {"fields": {}}
    old = req["spec"]
    schema = fields(old)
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
        changes = {k: f["value"] for k, f in fields(spec).items() if k in schema and f["value"] != schema[k]["value"]}
    else:
        components = [k for k in changes if schema.get(k, {}).get("component")]
        if components and len(changes) > 1 and not (components == ["rule"] and changes["rule"] is True
                and changes.keys() <= {"rule", "tcp_port", "tcp_source"}):
            invalid()
        if not patch(spec, schema, changes):
            if action == "apply":
                invalid()
            dependency = SERVER if old["ec2_subnet_index"] == int(components[0][-1]) else VPC
            return dict(valid=False, error="dependency", effects=[dependency], affected=[scope, dependency],
                        changes=changes, outside=[], quotes=[])
        if scope not in [f["node"] for k, f in schema.items() if f["node"] != "*" and (k in changes or not f.get("component") or f["value"])]:
            invalid()
    if undo and len(old["subnet_cidrs"]) != len(spec["subnet_cidrs"]):
        if len(old["subnet_cidrs"]) > len(spec["subnet_cidrs"]):
            changes = {"drop" + str(next(i for i, v in enumerate(old["subnet_cidrs"]) if v not in spec["subnet_cidrs"])): False}
        else:
            changes = {"append": True}
    if spec == old:
        invalid()
    changes = {k: v for k, v in changes.items() if v != schema[k]["value"]}
    # Include implicit changes (e.g. removing EC2 also removes its security group).
    changed = {k for k in old.keys() | spec.keys() if old.get(k) != spec.get(k)}
    affected = {schema[k]["node"] for k in changes}
    if changed & {"ami", "instance_type", "ec2_subnet_index"}:
        affected.add(SERVER)
    if changed & {"tcp_port", "tcp_source"}:
        affected.add(GROUP)
    if changed & {"bucket_name", "versioning"}:
        affected.add(BUCKET)
    for i, (before, after) in enumerate(zip(old["subnet_cidrs"], spec["subnet_cidrs"])):
        if before != after:
            affected.add(subnet(i))
    if undo:
        scope = next((schema[k]["node"] for k in changes if schema[k]["node"] != "*"), "")
    if "ec2" in changes:
        affected.add(GROUP)
    if "append" in changes or any(k.startswith("drop") for k in changes):
        affected.add("aws_route_table.isolated")
    if "*" in affected or VPC in affected:
        affected.update(f["node"] for f in schema.values() if (not f.get("component") or f["value"]) and ("*" in affected or f["node"] != BUCKET))
        if old["vpc"]:
            affected.add("aws_route_table.isolated")
        if old["ec2"]:
            affected.add(GROUP)
    if old["ec2"] and subnet(old["ec2_subnet_index"]) in affected:
        affected.add(SERVER)
    preview = dict(affected=sorted(affected - {"*"}), changes=changes, valid=False,
                   replacement=bool(changes.keys() & {"region", "bucket_name", "vpc_cidr"}
                                    or SERVER in affected and any(k.startswith("subnet") for k in changes)))
    if "region" in changes and old.get("ami") not in (None, "variable"):
        if action == "apply":
            invalid()
        return dict(preview, error="ami", quotes=[], effects=[SERVER], outside=[])
    if undo and changes.get("append"):
        preview["restored"] = next(v for v in spec["subnet_cidrs"] if v not in old["subnet_cidrs"])
    preview["public"] = (wide_open(spec.get("tcp_source") or "") and
                         (old.get("tcp_source"), old.get("tcp_port")) != (spec["tcp_source"], spec.get("tcp_port")))
    preview["replacement"] |= bool(old["s3"] and not spec["s3"] or old["ec2"] and not spec["ec2"])
    preview["effects"] = [node for node in preview["affected"] if node != scope]
    preview["outside"] = [k for k in changes if schema[k]["node"] not in ("*", scope) and not undo]
    evidence = body.get("evidence")
    history = run if evidence is None else {"messages": [{"role": "user", "text": evidence}]}
    evidence_changes = dict(changes)
    if preview["public"] and "tcp_source" in schema:
        evidence_changes["tcp_source"] = spec["tcp_source"]
    preview["quotes"] = intent(history, schema, evidence_changes)
    try:
        updated = run["previous_requirements"] if undo else requirements(spec, req, changed)
        if updated["spec"] != spec:
            raise ValueError
    except (ValueError, AgentError):
        if action == "apply":
            invalid()
        return dict(preview, error="bucket" if "bucket_name" in changes else "network")
    workflow = Workflow(terraform=service.workflow.terraform, validation=service.workflow.validation)
    result = workflow.run("", [], lambda *_: None, frozen=updated)
    preview["checks"] = [{"id": c["id"], "status": c["status"]} for c in result["report"]["checks"]]
    if result["status"] == "SUCCEEDED":
        preview["valid"] = run["files"]["main.tf"] != result["files"]["main.tf"]
        before, after = run["files"], result["files"]
        preview["changed_files"] = sorted(name for name in before.keys() | after.keys()
                                          if before.get(name) != after.get(name))
    payload = json.dumps([run_id, run["run_version"], scope, undo, evidence, updated, preview,
                          result["report"].get("candidate_sha256")], sort_keys=True)
    token = hmac.digest(_PREVIEW_KEY, payload.encode(), "sha256").hex()
    if action == "preview":
        if preview["valid"]:
            preview.update(token=token, sources=[{k: item["files"][k] for k in
                           ("graph.json", "manifest.json", "main.tf")} for item in (run, result)])
        return preview
    if (not preview["valid"] or body.get("token") != token
            or preview["public"] and body.get("public") is not True
            or (preview["quotes"] or preview["outside"]) and body.get("confirmed") is not True):
        invalid()
    note = describe(schema, changes, body["language"] == "vi", undo)
    return service.store.apply_edit(run_id, body["version"], updated, result,
                                    dict(role="assistant", kind="text", text=note, language=body["language"]))
