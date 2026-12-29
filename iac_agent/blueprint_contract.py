"""Bounded create-only subset of magi.aws-blueprint.v1. No Terraform expressions."""
import ipaddress
import json
import re

from .catalog import valid_bucket
from .providers import AgentError
from .terraform import PUBLIC_ACCESS_FLAGS

VERSION = "magi.aws-blueprint.v1"
RULE = dict(protocol=str, from_port=int, to_port=int, cidr_blocks=[str])
PROPERTIES = {
    "ec2.vpc": dict(cidr_block=str, enable_dns_hostnames=bool, enable_dns_support=bool),
    "ec2.subnet": dict(cidr_block=str, availability_zone=str, map_public_ip_on_launch=bool),
    "ec2.internet_gateway": {}, "ec2.route_table": {}, "ec2.route_table_association": {},
    "ec2.route": dict(destination_cidr_block=str),
    "ec2.eip": {}, "ec2.nat_gateway": {},
    "ec2.security_group": dict(name=str, ingress=[RULE], egress=[RULE]),
    "ec2.security_group_rule": dict(RULE, type=str),
    "ec2.instance": dict(count=int, image_id=str, instance_type=str, availability_zone=str,
                         associate_public_ip_address=bool, key_name=str),
    "s3.bucket": dict(name=str, public_access_block=dict.fromkeys(PUBLIC_ACCESS_FLAGS, bool),
                      versioning=dict(versioning_configuration=[dict(status=str)]),
                      server_side_encryption_configuration=dict(rule=[
                          dict(apply_server_side_encryption_by_default=[dict(sse_algorithm=str)])])),
    "iam.role": dict(name=str), "iam.instance_profile": dict(name=str),
    "iam.role_policy_attachment": {}, "iam.policy": dict(name=str), "iam.role_policy": dict(name=str),
    "dynamodb.table": dict(name=str, hash_key=str, range_key=str, billing_mode=str,
                           ttl=[dict(attribute_name=str, enabled=bool)], point_in_time_recovery=[dict(enabled=bool)],
                           server_side_encryption=[dict(enabled=bool)]),
}
for kind, properties in PROPERTIES.items():
    if kind not in ("ec2.route", "ec2.route_table_association", "ec2.security_group_rule",
                    "iam.role_policy_attachment", "iam.role_policy"):
        properties["tags"] = dict

ENUMS = dict(protocol=("tcp", "udp"), type=("ingress", "egress"), billing_mode=("PROVISIONED", "PAY_PER_REQUEST"),
             status=("Enabled", "Disabled", "Suspended"), sse_algorithm=("AES256", "aws:kms"))


def refuse(*parts):
    # Only short identifiers may be echoed to chat, never free-form model text.
    labels = [part if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,159}", part) else "invalid_field"
              for part in parts]
    raise AgentError("UNSUPPORTED_REQUIREMENT", "Ngoài catalog: blueprint; " + "; ".join(dict.fromkeys(labels)))


def require(ok, path):
    if not ok:
        refuse(path)


def bounded(value, depth=0, path="blueprint"):
    require(depth < 12, "blueprint.depth")
    if isinstance(value, (list, dict)):
        require(len(value) <= 512, "blueprint.size")
        if isinstance(value, dict):
            require(all(type(k) is str for k in value), "blueprint.key")
            for key, item in value.items():
                bounded(key, depth + 1, path + ".key")
                bounded(item, depth + 1, path + "." + key)
        else:
            for index, item in enumerate(value):
                bounded(item, depth + 1, f"{path}.{index}")
    elif isinstance(value, str):
        require(0 < len(value) <= 2048 and not re.search(r'\$\{|%\{|<<|[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]', value),
                path + ".literal")
    else:
        require(value is None or type(value) is bool or type(value) is int and 0 <= value <= 65535, path)


def fields(value, schema, path, optional=False):
    require(type(value) is dict, path)
    if value.keys() - schema.keys():
        refuse(*(path + "." + key for key in sorted(value.keys() - schema.keys())))
    if not optional:
        require(value.keys() == schema.keys(), path)
    for key, item in value.items():
        check(item, schema[key], path + "." + key, key)


def check(value, schema, path, key):
    if isinstance(schema, list):
        require(type(value) is list and 1 <= len(value) <= (32 if key in ("ingress", "egress", "cidr_blocks") else 1), path)
        for item in value:
            check(item, schema[0], path, key)
    elif isinstance(schema, dict):
        fields(value, schema, path, key in ("ttl", "public_access_block"))
        if key in ("ingress", "egress"):
            require(value["from_port"] <= value["to_port"], path)
    else:
        require(type(value) in (schema if isinstance(schema, tuple) else (schema,)), path)
        if key == "tags":
            require(len(value) <= 50 and all(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,126}', k)
                    and isinstance(v, str) and len(v) <= 256 for k, v in value.items()), path)
        elif key in ENUMS and path != "blueprint.resource.type":
            require(value in ENUMS[key], path)
        elif key in ("cidr_blocks", "cidr_block", "destination_cidr_block"):
            try:
                net = ipaddress.IPv4Network(value)
            except ValueError:
                refuse(path)
            require(str(net) == value and (key != "cidr_block" or 16 <= net.prefixlen <= 28), path)
        elif key in ("from_port", "to_port"):
            require(0 <= value <= 65535, path)
        elif key == "count":
            require(1 <= value <= 32, path)
        elif key == "instance_type":
            require(re.fullmatch(r"[a-z0-9-]+\.[a-z0-9-]+", value), path)
        elif key == "image_id":
            require(re.fullmatch(r"ami-[a-zA-Z0-9]+", value), path)
        elif key == "availability_zone":
            require(re.fullmatch(r'[a-z]{2}(-[a-z]+)+-\d[a-z]', value), path)


def grounded(b, texts):
    """Every requested value must quote the person's words; a model may not add its own."""
    paths = set()
    for item in b["evidence"]:
        if not any(item["quote"] in text for text in texts):
            raise AgentError("MODEL_OUTPUT_INVALID", "Blueprint quotes words the user did not write.")
        paths.add(item["path"])
    for i, row in enumerate(b["resources"]):
        base = f"/resources/{i}"
        for path in [base + "/type", *(f"{base}/properties/{key}" for key in row["properties"]),
                     *(f"{base}/depends_on/{n}" for n in range(len(row["depends_on"])))]:
            if not any(p == path or p.startswith(path + "/") for p in paths):
                raise AgentError("MODEL_OUTPUT_INVALID", "Blueprint contains a value without evidence.")
    return b


def validate_blueprint(b):
    require(type(b) is dict, "blueprint")
    bounded(b)
    require(len(json.dumps(b)) <= 131072, "blueprint.size")
    fields(b, dict(version=str, intent=str, cloud=str, output_format=str, region=(str, type(None)),
                   resources=list, observed_resources=list, constraints=dict, evidence=list, questions=list,
                   conflicts=list, proposals=list, ready=bool), "blueprint")
    require(b["version"] == VERSION and b["cloud"] == "aws", "blueprint.version")
    require(b["intent"] == "create", "blueprint.intent")
    require(1 <= len(b["resources"]) <= 64, "blueprint.resources")
    require(b["output_format"] in ("terraform", "cloudformation"), "blueprint.output_format")
    require(b["region"] is None or isinstance(b["region"], str)
            and re.fullmatch(r'[a-z]{2}(-[a-z]+)+-\d', b["region"]), "blueprint.region")
    for key in ("observed_resources", "conflicts", "proposals"):
        require(not b[key], "blueprint." + key)
    for item in b["evidence"]:
        fields(item, dict(path=str, source=str, quote=str), "blueprint.evidence")
    fields(b["constraints"], dict(require_fixed_region=bool, chosen_by_default=list), "blueprint.constraints", True)
    require(all(isinstance(x, str) for x in b["constraints"].get("chosen_by_default", [])), "blueprint.constraints")
    blocked = b["constraints"].get("require_fixed_region", False) and b["region"] is None
    paths = set()
    for q in b["questions"]:
        require(isinstance(q, dict), "blueprint.questions")
        fields(q, dict(path=str, blocking=bool, question=str, options=list), "blueprint.questions")
        path = q["path"]
        require(q["blocking"] and path not in paths, "blueprint.questions")
        paths.add(path)
        if path == "/region":
            require(b["region"] is None, "blueprint.region")
        else:
            match = re.fullmatch(r"/resources/([0-9]{1,2})/properties/subnet", path)
            require(match and int(match[1]) < len(b["resources"]), "blueprint.questions")
        require(2 <= len(q["options"]) <= 4, "blueprint.options")
        for o in q["options"]:
            require(isinstance(o, dict), "blueprint.options")
            fields(o, dict(value=str, label=str, description=str, **({"recommended": bool} if "recommended" in o else {})),
                   "blueprint.options")
            require(o.get("recommended", True), "blueprint.options")
        require(sum("recommended" in o for o in q["options"]) == 1 and
                len({o["value"] for o in q["options"]}) == len(q["options"]), "blueprint.options")
    require(b["ready"] == (not blocked and not paths), "blueprint.ready")
    ids = set()
    for r in b["resources"]:
        fields(r, dict(id=str, type=str, operation=str, properties=dict, depends_on=list), "blueprint.resource")
        name = r["id"]
        require(re.fullmatch("[a-z][a-z0-9_]{0,62}", name) and name not in ids, "blueprint.id")
        ids.add(name)
        require(r["operation"] == "create", "blueprint.operation")
    for path in paths - {"/region"}:
        row = b["resources"][int(path.split("/")[2])]
        require(row["type"] == "ec2.instance", "blueprint.questions")
    missing = [r["type"] for r in b["resources"] if r["type"] not in PROPERTIES]
    if missing:
        refuse(*missing)
    for r in b["resources"]:
        deps, t, p = r["depends_on"], r["type"], r["properties"]
        require(all(isinstance(d, str) and d in ids and d != r["id"] for d in deps)
                and len(set(deps)) == len(deps), t + ".depends_on")
        fields(p, PROPERTIES[t], t, True)
        if "name" in p:
            value = p["name"]
            if t == "s3.bucket":
                require(valid_bucket(value), t + ".name")
            elif t.startswith("iam."):
                require(re.fullmatch(r"[a-zA-Z0-9+=,.@_-]+", value) and len(value) <= (64 if t == "iam.role" else 128), t + ".name")
            elif t == "dynamodb.table":
                require(re.fullmatch(r"[a-zA-Z0-9_.-]{3,255}", value), t + ".name")
            else:
                require(len(value) <= 255 and not value.startswith("sg-"), t + ".name")
        if t == "ec2.security_group_rule":
            require(p.get("from_port", 0) <= p.get("to_port", 65535), t + ".ports")
    return b
