"""Editable values for the single HTTP server profile."""

import ipaddress

from ..edits_common import GROUP, SERVER, invalid, wide_open
from .intake import INSTANCE_TYPES, REGIONS, VERSION, resolve

SIZES = {value: key for key, value in INSTANCE_TYPES.items()}
DEFAULTS = {"disk_size": 20, "http_source": "0.0.0.0/0"}


def fields(spec):
    def field(key, label, default=None, node=SERVER, **limits):
        return dict(node=node, label=label, default=default, value=spec.get(key, default), **limits)

    return {
        "instance_type": field("instance_type", "Server size (instance type)", "t3.micro", options=list(SIZES)),
        "disk_size": field("disk_size", "System disk (GiB)", 20, min=20, max=16384),
        "application": field("application", "Application label", limit=1000),
        "delivery": field("delivery", "Installation", "prepare", options=["prepare", "container"]),
        "image": field("image", "Public Docker image", "", limit=1000),
        "port": field("port", "HTTP port inside Docker", 0, min=1, max=65535),
        "http_source": field("http_source", "Allowed source for HTTP 80 (IPv4 CIDR)", "0.0.0.0/0", GROUP, limit=18),
        "region": field("region", "Location (AWS Region)", "ap-southeast-1", "*", options=list(REGIONS)),
    }


def patch(spec, schema, changes):
    spec.update(changes)
    spec["size"] = SIZES[spec["instance_type"]]
    if spec["delivery"] == "prepare":
        if changes.keys() & {"image", "port"}:
            invalid()
        if "delivery" in changes:
            spec.pop("image", None)
            spec.pop("port", None)
    if "application" in changes and (not spec["application"].strip() or not spec["application"].isprintable()):
        invalid()
    if "http_source" in changes:
        source = changes["http_source"]
        try:
            if str(ipaddress.IPv4Network(source)) != source:
                invalid()
        except ValueError:
            invalid()
    for key, default in DEFAULTS.items():
        if spec.get(key) == default:
            del spec[key]


def requirements(spec, previous, changed):
    facts = {k: v for k, v in spec.items() if k not in ("language", "instance_type", "deferred_requirements")}
    accepted, question = resolve(facts, spec["deferred_requirements"], spec["language"] == "vi")
    if question:
        invalid()
    assumptions = [a for a in previous["assumptions"] if a["field"] not in changed]
    for index, item in enumerate(assumptions):
        if item["field"] == "network" and "http_source" in changed:
            access = "restricted" if "http_source" in spec else "public"
            assumptions[index] = dict(item, value=f"{access} HTTP, SSM administration")
        facts.pop(item["field"], None)
    return dict(previous, spec=accepted, facts=facts, assumptions=assumptions)


def effects(old, spec, schema, changes, changed, undo):
    affected = {schema[k]["node"] for k in changes}
    if "region" in changes:
        affected.update({SERVER, GROUP, "aws_vpc.app", "aws_subnet.public",
                         "aws_route_table.public", "aws_internet_gateway.app"})
    public = False
    if "http_source" in changes:
        affected.add(SERVER)
        before = ipaddress.IPv4Network(schema["http_source"]["value"])
        after = ipaddress.IPv4Network(changes["http_source"])
        public = before.subnet_of(after) or (not after.subnet_of(before) and wide_open(str(after)))
    if spec["delivery"] == "prepare":
        changes.pop("image", None)
        changes.pop("port", None)
    return dict(public=public, affected=sorted(affected - {"*"}), changes=changes, valid=False,
                replacement=bool(changed & {"region", "delivery", "image", "port"})
                or spec.get("disk_size", 20) < old.get("disk_size", 20))
