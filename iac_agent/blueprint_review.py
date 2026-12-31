"""Audit parsed HCL against the original label, independently of planning."""
import json

from .blueprint_contract import SERVICES
from .terraform import ref
from .traffic import group_instance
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
    groups = resources.get("aws_autoscaling_group", {})
    if groups:
        # Compare the template's effective EC2 properties against the original server requirement.
        try:
            servers = {n: group_instance(resources, g) | {"scaling": g} for n, g in groups.items()}
        except (KeyError, IndexError, TypeError, AttributeError):
            return doc, ["ec2.instance.scaling"]
        if resources.get("aws_instance") or set(groups) != {r["id"] for r in label["resources"] if "scaling" in r["properties"]}:
            errors.append("ec2.instance.scaling")
        resources = resources | {"aws_instance": servers}
    if label["region"] and doc["provider"]["aws"]["region"] != label["region"]:
        errors.append("blueprint.region")
    types = {r["id"]: r["type"] for r in label["resources"]}
    addresses = {n: SERVICES[t][0] if t in SERVICES else "aws_" + t.removeprefix("ec2.").replace(".", "_") for n, t in types.items()}
    expected = set(additions)
    emitted = {(kind, name) for kind, group in resources.items() for name in group}
    errors.extend(kind + "." + name for kind, name in sorted(expected - emitted))
    for r in label["resources"]:
        name = r["id"]
        if name in deferred and r["type"] in ("ecs.service", "iam.policy", "iam.role_policy", "iam.role_policy_attachment", "ec2.security_group_rule"):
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
            if t == "aws_db_instance":
                actual = body.get({"name": "identifier", "instance_type": "instance_class"}.get(key, key))
            if t == "aws_lb_target_group" and key == "health_check":
                actual = [actual]
            if t == "aws_lb_listener" and key == "protocol" and value == "HTTPS" and "certificate_arn" not in r["properties"]:
                value = "HTTP"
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
            if name in groups and types[dep] in ("s3.bucket", "sqs.queue"):
                policy = resources.get("aws_iam_role_policy", {}).get(name, {})
                resource = ref(f"{addresses[dep]}.{dep}.arn") + ("/*" if types[dep] == "s3.bucket" else "")
                profile = body.get("iam_instance_profile")
                ok = resource in policy.get("policy", "") and any(
                    profile == ref(f"aws_iam_instance_profile.{key}.name") and p["role"] == policy.get("role")
                    for key, p in resources.get("aws_iam_instance_profile", {}).items())
            elif r["type"] in SERVICES:
                ok = service_link(resources, t, body, addresses[dep], dep)
            elif t == "aws_instance" and types[dep] == "ec2.security_group":
                ok = reference in body.get("vpc_security_group_ids", [])
            else:
                ok = body.get(field) == reference
            if not ok:
                errors.append(name + "." + field)
    for kind, group in resources.items():
        for name in group:
            if (kind, name) not in expected:
                errors.append(kind + "." + name)
    if any(t in SERVICES for t in types.values()):
        try:
            audit(resources, errors, label)
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            errors.append("blueprint.service_link")
    return doc, errors


def warnings(doc):
    for kind, group in doc["resource"].items():
        for name, body in group.items():
            address = kind + "." + name
            if body.get("publicly_accessible"):
                yield address, "Public RDS / RDS công khai"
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


def service_link(resources, t, body, target, name):
    address = target + "." + name
    identifier = ref(address + ".id")
    arn = ref(address + ".arn")
    network = body.get("network_configuration", body)
    if target == "aws_subnet":
        return identifier in network.get("subnets", network.get("subnet_ids", []))
    if target == "aws_vpc" and t == "aws_lb":
        return all(resources["aws_subnet"][s.split(".")[1]]["vpc_id"] == identifier for s in body["subnets"])
    if target == "aws_vpc":
        return identifier == body.get("vpc_id")
    if target == "aws_security_group" and t != "aws_db_instance":
        return identifier in network.get("security_groups", [])
    if t == "aws_db_instance" and target != "aws_db_subnet_group":
        client = resources[target][name]
        groups = ([identifier] if target == "aws_security_group" else client.get("vpc_security_group_ids")
                  or client["network_configuration"]["security_groups"])
        return any(rule.get("source_security_group_id") in groups and rule["type"] == "ingress"
                   and rule["security_group_id"] in body["vpc_security_group_ids"]
                   for rule in resources.get("aws_security_group_rule", {}).values())
    if target == "aws_instance":
        if name in resources.get("aws_autoscaling_group", {}):
            return any(tg is body and ref(f"aws_lb_target_group.{key}.arn") in resources["aws_autoscaling_group"][name]["target_group_arns"]
                       for key, tg in resources.get("aws_lb_target_group", {}).items())
        return any(a["target_id"] in (identifier, ref(address + "[count.index].id"))
                   for a in resources.get("aws_lb_target_group_attachment", {}).values())
    if target == "aws_lb_listener":
        return ref(address) in body.get("depends_on", [])
    if target == "aws_lb_target_group":
        return body.get("default_action", body.get("load_balancer", {})).get("target_group_arn") == arn
    if target == "aws_sqs_queue":
        return any(ref(address + ".url") in task["container_definitions"]
                   for task in resources.get("aws_ecs_task_definition", {}).values())
    if target == "aws_cloudwatch_log_group":
        return ref(address + ".name") in body["container_definitions"]
    if target == "aws_db_subnet_group":
        return body.get("db_subnet_group_name") == ref(address + ".name")
    return body.get({"aws_ecs_cluster": "cluster", "aws_ecs_task_definition": "task_definition",
                     "aws_lb": "load_balancer_arn"}.get(target)) == arn


def audit(resources, errors, label):
    """Follow the emitted references, including implicit links absent from the request."""
    def check(ok, path):
        if not ok:
            errors.append(path)

    def lookup(t, value, attr="id"):
        for n, body in resources.get(t, {}).items():
            if value == ref(f"{t}.{n}.{attr}"):
                return body
        raise ValueError(t)

    def gateway(s):
        for a in resources.get("aws_route_table_association", {}).values():
            if a["subnet_id"] == s:
                for route in resources.get("aws_route", {}).values():
                    if route["route_table_id"] == a["route_table_id"] and route["destination_cidr_block"] == "0.0.0.0/0":
                        return route.get("gateway_id") or route["nat_gateway_id"]

    def zones(ids, public):
        rows = [lookup("aws_subnet", s) for s in ids]
        check(len(ids) >= 2 and len({r["vpc_id"] for r in rows}) == 1 and len({r["availability_zone"] for r in rows}) == len(ids),
              "blueprint.availability_zone")
        for s in ids:
            if public:
                check(lookup("aws_internet_gateway", gateway(s))["vpc_id"] == rows[0]["vpc_id"], "blueprint.gateway")
            else:
                check(not str(gateway(s)).startswith("${aws_internet_gateway."), "blueprint.private")

    rules = list(resources.get("aws_security_group_rule", {}).values())

    def restricted(groups, port, sources):
        found = set()
        for group in groups:
            sg = lookup("aws_security_group", group)
            incoming = [r for r in rules if r["security_group_id"] == group and r["type"] == "ingress"]
            for r in incoming + sg.get("ingress", []):
                if r["from_port"] <= port <= r["to_port"]:
                    source = r.get("source_security_group_id")
                    check(source in sources and r["protocol"] == "tcp" and not r.get("cidr_blocks"), "blueprint.ingress")
                    found.add(source)
                    check(any(e["type"] == "egress" and e["security_group_id"] == source
                              and e.get("source_security_group_id") == group and e["from_port"] == e["to_port"] == port
                              for e in rules), "blueprint.egress")
        check(found == sources, "blueprint.security_group")

    rows = {row["id"]: row for row in label["resources"]}
    if resources.get("aws_lb_target_group") and not any(row["type"] == "ecs.service" for row in rows.values()):
        targets = {n for n, r in rows.items() if r["type"] == "ec2.instance"}
        explicit = {dep for r in rows.values() if r["type"] == "elbv2.target_group" for dep in r["depends_on"]}
        expected = targets & explicit or targets
        actual = resources.get("aws_lb_target_group_attachment", {})
        groups = resources.get("aws_autoscaling_group", {})
        check(set(actual) | set(groups) == expected and not set(actual) & set(groups), "elbv2.target_group.targets")
        for n, a in actual.items():
            vm = resources["aws_instance"][n]
            value = n + ("[count.index]" if "count" in vm else "")
            check(a["target_id"] == ref(f"aws_instance.{value}.id") and a.get("count") == vm.get("count"),
                  "elbv2.target_group.target_id")
            lookup("aws_lb_target_group", a["target_group_arn"], "arn")
    for lb in resources.get("aws_lb", {}).values():
        zones(lb["subnets"], not lb["internal"])
        front = lookup("aws_security_group", lb["security_groups"][0])
        check(len(lb["security_groups"]) == 1 and front["vpc_id"] == lookup("aws_subnet", lb["subnets"][0])["vpc_id"],
              "elbv2.load_balancer.security_groups")
    for group in resources.get("aws_db_subnet_group", {}).values():
        zones(group["subnet_ids"], any(d.get("publicly_accessible") for d in resources.get("aws_db_instance", {}).values()))
    for listener in resources.get("aws_lb_listener", {}).values():
        lb = lookup("aws_lb", listener["load_balancer_arn"], "arn")
        vpc = lookup("aws_vpc", lookup("aws_subnet", lb["subnets"][0])["vpc_id"])
        cidr = vpc["cidr_block"] if lb["internal"] else "0.0.0.0/0"
        ingress = [r for r in rules if r["security_group_id"] in lb["security_groups"] and r["type"] == "ingress"]
        check(len(ingress) == 1 and ingress[0].get("cidr_blocks") == [cidr]
              and ingress[0]["from_port"] == ingress[0]["to_port"] == listener["port"], "elbv2.listener.ingress")
        action = listener["default_action"]
        tg = lookup("aws_lb_target_group", action["target_group_arn"], "arn")
        check(listener["protocol"] not in ("HTTPS", "TLS") or listener.get("certificate_arn"), "elbv2.listener.certificate_arn")
        check(action["type"] == "forward" and tg["vpc_id"] == lookup("aws_subnet", lb["subnets"][0])["vpc_id"],
              "elbv2.listener.forward")
        for n, group in resources.get("aws_autoscaling_group", {}).items():
            zones(group["vpc_zone_identifier"], False)
            vm = resources["aws_instance"][n]
            template = resources["aws_launch_template"][n]
            low = group["min_size"]
            check(group["instance_refresh"] == dict(strategy="Rolling", preferences=dict(
                      min_healthy_percentage=0 if low == 1 else 50)), "autoscaling.refresh")
            check(group["target_group_arns"] == [action["target_group_arn"]] and tg["target_type"] == "instance"
                  and group["health_check_type"] == "EC2" and group["health_check_grace_period"] == 300
                  and group["desired_capacity"] == low and len(group["vpc_zone_identifier"]) == 2
                  and group["launch_template"] == dict(id=ref(f"aws_launch_template.{n}.id"),
                                                       version=ref(f"aws_launch_template.{n}.latest_version"))
                  and template["metadata_options"]["http_tokens"] == "required"
                  and vm["associate_public_ip_address"] is False and vm["root_block_device"]["encrypted"] is True
                  and vm["root_block_device"]["volume_type"] == "gp3", "ec2.instance.scaling")
            restricted(vm["vpc_security_group_ids"], tg["port"], set(lb["security_groups"]))
            policy = resources.get("aws_autoscaling_policy", {}).get(n)
            check(bool(policy) == (group["max_size"] > low), "autoscaling.policy")
            if policy:
                tracking = policy["target_tracking_configuration"]
                check(policy["autoscaling_group_name"] == ref(f"aws_autoscaling_group.{n}.name")
                      and policy["policy_type"] == "TargetTrackingScaling" and tracking["target_value"] == 50
                      and tracking["predefined_metric_specification"]["predefined_metric_type"] == "ASGAverageCPUUtilization",
                      "autoscaling.policy")
        for attachment in resources.get("aws_lb_target_group_attachment", {}).values():
            check(attachment["target_group_arn"] == action["target_group_arn"] and tg["target_type"] == "instance"
                  and attachment["port"] == tg["port"], "elbv2.target_group.attachment")
            vm = lookup("aws_instance", attachment["target_id"].replace("[count.index]", ""))
            restricted(vm["vpc_security_group_ids"], tg["port"], set(lb["security_groups"]))
    for task in resources.get("aws_ecs_task_definition", {}).values():
        role = task["execution_role_arn"]
        trust = json.loads(lookup("aws_iam_role", role, "arn")["assume_role_policy"])
        check(trust["Statement"][0]["Principal"]["Service"] == "ecs-tasks.amazonaws.com", "ecs.trust")
        check(any(a["role"] == role.replace(".arn}", ".name}") and
                  a["policy_arn"] == "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
                  for a in resources["aws_iam_role_policy_attachment"].values()), "ecs.execution_role")
        container = json.loads(task["container_definitions"])[0]
        check(container["logConfiguration"]["logDriver"] == "awslogs" and task["requires_compatibilities"] == ["FARGATE"],
              "ecs.task_definition")
        lookup("aws_cloudwatch_log_group", container["logConfiguration"]["options"]["awslogs-group"], "name")
    for service in resources.get("aws_ecs_service", {}).values():
        lookup("aws_ecs_cluster", service["cluster"], "arn")
        task = lookup("aws_ecs_task_definition", service["task_definition"], "arn")
        network = service["network_configuration"]
        groups = network["security_groups"]
        check(service["launch_type"] == "FARGATE" and task["network_mode"] == "awsvpc", "ecs.network")
        check(any(r["type"] == "egress" and r["security_group_id"] in groups and r["protocol"] == "tcp"
                  and r["from_port"] == r["to_port"] == 443 and r.get("cidr_blocks") == ["0.0.0.0/0"]
                  for r in rules), "ecs.https")
        for subnet in network["subnets"]:
            if network["assign_public_ip"]:
                lookup("aws_internet_gateway", gateway(subnet))
            else:
                nat = lookup("aws_nat_gateway", gateway(subnet))
                lookup("aws_eip", nat["allocation_id"])
                lookup("aws_internet_gateway", gateway(nat["subnet_id"]))
        if resources.get("aws_lb_listener"):
            mapping = service["load_balancer"]
            tg = lookup("aws_lb_target_group", mapping["target_group_arn"], "arn")
            container = json.loads(task["container_definitions"])[0]
            check(tg["target_type"] == "ip" and tg["port"] == mapping["container_port"] == container["portMappings"][0]["containerPort"]
                  and mapping["container_name"] == container["name"], "ecs.target")
            for n, listener in resources["aws_lb_listener"].items():
                check(ref("aws_lb_listener." + n) in service["depends_on"] and
                      listener["default_action"]["target_group_arn"] == mapping["target_group_arn"], "ecs.listener")
                restricted(groups, tg["port"], set(lookup("aws_lb", listener["load_balancer_arn"], "arn")["security_groups"]))
        container = json.loads(task["container_definitions"])[0]
        for env in container.get("environment", []):
            if env["name"] == "QUEUE_URL":
                lookup("aws_sqs_queue", env["value"], "url")
                role = task["task_role_arn"]
                lookup("aws_iam_role", role, "arn")
                check(any(p["role"] == role.replace(".arn}", ".name}") and
                          json.loads(p["policy"])["Statement"][0]["Resource"] == env["value"].replace(".url}", ".arn}")
                          for p in resources["aws_iam_role_policy"].values()), "ecs.queue")
    for n, db in resources.get("aws_db_instance", {}).items():
        original = rows[n]["properties"]
        check(db["publicly_accessible"] == original.get("publicly_accessible", False)
              and db["deletion_protection"] == original.get("deletion_protection", True), "rds.access")
        lookup("aws_db_subnet_group", db["db_subnet_group_name"], "name")
        check(db["storage_encrypted"] and db["manage_master_user_password"] and "password" not in db and
              db["backup_retention_period"] == 7 and not db["skip_final_snapshot"] and db["final_snapshot_identifier"], "rds.safety")
        clients = {v["vpc_security_group_ids"][0] for v in resources.get("aws_instance", {}).values()}
        clients.update(s["network_configuration"]["security_groups"][0] for s in resources.get("aws_ecs_service", {}).values())
        explicit = rows[n]["depends_on"]
        selected = {ref(f"aws_security_group.{d}.id") for d in explicit if rows[d]["type"] == "ec2.security_group"}
        servers = {resources["aws_instance"][d]["vpc_security_group_ids"][0] for d in explicit if rows[d]["type"] == "ec2.instance"}
        restricted(db["vpc_security_group_ids"], db["port"], selected or servers or clients)
