"""Editable resources in the isolated catalog."""

import ipaddress

from . import catalog
from .edits_common import GROUP, SERVER, invalid, wide_open

VERSION = catalog.CATALOG_VERSION
VPC = "aws_vpc.app"
BUCKET = "aws_s3_bucket.app"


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


def patch(spec, schema, changes):
    components = [k for k in changes if schema.get(k, {}).get("component")]
    if components and len(changes) > 1 and not (components == ["rule"] and changes["rule"] is True
            and changes.keys() <= {"rule", "tcp_port", "tcp_source"}):
        invalid()
    if changes.keys() & {"tcp_port", "tcp_source"} and "tcp_port" not in spec and changes.get("rule") is not True:
        invalid()
    for key, value in changes.items():
        field = schema[key]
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
                return SERVER if spec["ec2_subnet_index"] == i else VPC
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


def effects(old, spec, schema, changes, changed, undo):
    if undo and len(old["subnet_cidrs"]) != len(spec["subnet_cidrs"]):
        if len(old["subnet_cidrs"]) > len(spec["subnet_cidrs"]):
            changes.clear()
            index = next(i for i, v in enumerate(old["subnet_cidrs"]) if v not in spec["subnet_cidrs"])
            changes[f"drop{index}"] = False
        else:
            changes.clear()
            changes["append"] = True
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
        preview["error"] = "ami"
    if undo and changes.get("append"):
        preview["restored"] = next(v for v in spec["subnet_cidrs"] if v not in old["subnet_cidrs"])
    preview["replacement"] |= bool(old["s3"] and not spec["s3"] or old["ec2"] and not spec["ec2"])
    preview["public"] = wide_open(spec.get("tcp_source") or "") and bool(changed & {"tcp_source", "tcp_port"})
    return preview
