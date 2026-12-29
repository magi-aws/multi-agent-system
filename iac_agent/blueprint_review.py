"""Audit parsed HCL against the original label, independently of planning."""
from .edits_common import from_internet, wide_open
from .hcl import load_hcl

LINKS = {
    "ec2.vpc": ("vpc_id", "id"), "ec2.subnet": ("subnet_id", "id"),
    "ec2.internet_gateway": ("gateway_id", "id"), "ec2.nat_gateway": ("nat_gateway_id", "id"),
    "ec2.route_table": ("route_table_id", "id"), "ec2.eip": ("allocation_id", "id"),
    "ec2.instance": ("instance", "id"), "ec2.security_group": ("security_group_id", "id"),
    "iam.role": ("role", "name"), "iam.policy": ("policy_arn", "arn"),
    "iam.instance_profile": ("iam_instance_profile", "name"),
}


def matches(expected, actual):
    if type(expected) is not type(actual):
        return False
    if isinstance(expected, dict):
        return all(matches(v, actual.get(k)) for k, v in expected.items())
    if isinstance(expected, list):
        return len(expected) == len(actual) and all(matches(x, y) for x, y in zip(expected, actual))
    return expected == actual


def compare(label, source, additions=(), deferred=()):
    doc = load_hcl(source)
    resources = doc["resource"]
    errors = []
    if label["region"] and doc["provider"]["aws"]["region"] != label["region"]:
        errors.append("blueprint.region")
    types = {r["id"]: r["type"] for r in label["resources"]}
    addresses = {n: "aws_" + t.removeprefix("ec2.").replace(".", "_") for n, t in types.items()}
    expected = set(additions)
    emitted = {(kind, name) for kind, group in resources.items() for name in group}
    errors.extend(kind + "." + name for kind, name in sorted(expected - emitted))
    for r in label["resources"]:
        name = r["id"]
        if name in deferred and r["type"] in ("iam.policy", "iam.role_policy", "iam.role_policy_attachment", "ec2.security_group_rule"):
            continue
        t = addresses[name]
        expected.add((t, name))
        body = resources.get(t, {}).get(name)
        if body is None:
            errors.append(r["type"] + "." + name)
            continue
        if not matches(body.get("count", 1), r["properties"].get("count", 1)) or "for_each" in body:
            errors.append(name + ".count")
        if t == "aws_s3_bucket":
            for child in ("public_access_block", "server_side_encryption_configuration", "versioning"):
                if child == "versioning" and child not in r["properties"]:
                    continue
                child_type = t + "_" + child
                expected.add((child_type, name))
                if resources.get(child_type, {}).get(name, {}).get("bucket") != "${aws_s3_bucket." + name + ".id}":
                    errors.append(name + "." + child)
        for key, value in r["properties"].items():
            field = "ami" if key == "image_id" else key
            actual = body.get(field)
            if t == "aws_s3_bucket":
                if key == "name":
                    actual = body.get("bucket")
                elif key == "public_access_block":
                    actual = resources.get(t + "_" + key, {}).get(name)
                elif key == "versioning":
                    actual = {"versioning_configuration": [resources.get(t + "_" + key, {}).get(name, {}).get("versioning_configuration")]}
                elif key == "server_side_encryption_configuration":
                    rule = resources.get(t + "_" + key, {}).get(name, {}).get("rule", {})
                    actual = {"rule": [{"apply_server_side_encryption_by_default": [rule.get("apply_server_side_encryption_by_default")]}]}
            if not matches(value, actual):
                errors.append(name + "." + key)
        for dep in r["depends_on"]:
            field, attr = LINKS.get(types[dep], ("unsupported", "id"))
            reference = "${" + addresses[dep] + "." + dep + "." + attr + "}"
            if t == "aws_instance" and types[dep] == "ec2.security_group":
                ok = reference in body.get("vpc_security_group_ids", [])
            else:
                ok = body.get(field) == reference
            if not ok:
                errors.append(name + "." + field)
    for kind, group in resources.items():
        for name in group:
            if (kind, name) not in expected:
                errors.append(kind + "." + name)
    return doc, errors


def warnings(doc):
    for kind, group in doc["resource"].items():
        for name, body in group.items():
            address = kind + "." + name
            if kind == "aws_eip" or body.get("associate_public_ip_address") or body.get("map_public_ip_on_launch"):
                yield address, "public IP"
            if kind == "aws_s3_bucket_public_access_block":
                for field, value in body.items():
                    if value is False:
                        yield address, field + " = false"
            rules = [body] if kind == "aws_security_group_rule" else body.get("ingress", []) + body.get("egress", [])
            for rule in rules:
                for cidr in rule.get("cidr_blocks", []):
                    if from_internet(cidr) and wide_open(cidr):
                        yield address, f'{cidr} · {rule["protocol"]} {rule["from_port"]}-{rule["to_port"]}'
