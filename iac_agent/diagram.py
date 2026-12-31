"""Editable diagrams from the accepted Terraform document. Coordinates in canvas pixels."""

from collections import Counter
import json
import re
import textwrap
import xml.etree.ElementTree as ET

from . import activity
from .catalog import REGIONS
from .diagram_rules import FRAMES, ICONS, facts
from .terraform import PUBLIC_ACCESS_FLAGS
from .traffic import group_instance, public_ingress

ARCHITECTURE_STANDARD = "magi-aws.drawio.v2"
FONT = "fontFamily=Arial;fontSize=12;fontColor=#232F3E;labelBackgroundColor=#ffffff;html=0;"
# One icon with its label and up to two detail lines. Frames hug their content.
SLOT, TALL, EMPTY, EDGE = 252, 164, 48, 12
LANE = 40  # Between subnet rows, only when an arrow has to run there.
CENTER = 70  # From the top of a subnet to the middle of its first icon row.
ARROW = ("edgeStyle=orthogonalEdgeStyle;rounded=0;strokeWidth=1.25;strokeColor=#3D4E63;"
         "startArrow=none;endArrow=open;endFill=0;dashed=0;")

def display(name):
    words = re.split(r"[-_.\s]+", name)
    label = " ".join(w.upper() if w.lower() in {"magi", "db", "api", "llm", "aws", "sql", "ip", "ec2", "s3"}
                     else w if not w.islower() else w.capitalize() for w in words)
    return label if len(label) <= 20 else label[:10] + "…" + label[-9:]


def reference(value):
    return value[2:].rsplit(".", 1)[0] if isinstance(value, str) and value.startswith("${aws_") else None


def access(resources, paths):
    rules = [r for g in resources.get("aws_security_group", {}).values() for r in g.get("ingress", [])]
    rules += [r for r in resources.get("aws_security_group_rule", {}).values() if r.get("type") == "ingress"]
    danger = set()
    for rule in rules:
        if not ({"0.0.0.0/0", "::/0"} & set(rule.get("cidr_blocks", []) + rule.get("ipv6_cidr_blocks", []))):
            continue
        for port in (22, 23, 1433, 1521, 3306, 3389, 5432, 6379, 9200, 27017):
            if str(rule.get("protocol")) == "-1" or rule.get("from_port", 0) <= port <= rule.get("to_port", 0):
                danger.add(str(port))
    sources = []
    for path in paths:
        evidence = path["evidence"][-1]
        group = resources["aws_security_group"][evidence["terraform_address"].split(".")[1]]
        index = int(evidence["field"][8:-1])
        sources.extend(group["ingress"][index]["cidr_blocks"])
    return dict(paths=[p["label"] for p in paths], sources=sorted(set(sources)), danger=sorted(danger))


def permission(resources, source, target):
    """The role behind one line and what its policies allow on the other end, read from the code. None without a role."""
    def body(address):
        kind, _, key = (address or "").partition(".")
        return resources.get(kind, {}).get(key, {})

    def roles(address):
        value = body(address)
        if address.startswith("aws_ecs_service."):
            task = body(reference(value["task_definition"]))
            found = [task.get("task_role_arn"), task.get("execution_role_arn")]
        elif address.startswith("aws_autoscaling_group."):
            found = [body(reference(group_instance(resources, value).get("iam_instance_profile"))).get("role")]
        else:
            found = [value.get("role"), value.get("role_arn"), value.get("target", {}).get("role_arn")]
        return [role for role in map(reference, found) if role]

    def used(role, address):
        actions = []
        for grant in resources.get("aws_iam_role_policy", {}).values():
            if reference(grant["role"]) != role:
                continue
            for rule in json.loads(grant["policy"])["Statement"]:
                on, does = ([v] if isinstance(v, str) else v for v in (rule["Resource"], rule["Action"]))
                if any("${" + address + "." in r for r in on) or address == "bedrock" and does[0].startswith("bedrock:"):
                    actions += does
        if address.startswith("aws_cloudwatch_log_group.") and any(
                reference(a["role"]) == role and a["policy_arn"].endswith("/AmazonECSTaskExecutionRolePolicy")
                for a in resources.get("aws_iam_role_policy_attachment", {}).values()):
            actions += ["logs:CreateLogStream", "logs:PutLogEvents"]
        return list(dict.fromkeys(actions))

    for owner, other in ((source, target), (target, source)):
        for role in roles(owner):
            if actions := used(role, other):
                return dict(role=role, actions=actions)
    return None


def _layout(doc, candidate_hash, blueprint, defaults):
    resources = doc["resource"]
    region = doc.get("provider", {}).get("aws", {}).get("region", "")
    bodies = {f"{kind}.{key}": body for kind, rows in resources.items()
              if not kind.startswith("aws_s3_bucket_") and (blueprint or not kind.startswith("aws_iam_"))
              for key, body in rows.items()}
    kinds = {a: a.split(".")[0][4:] for a in bodies}
    scaling = {a: group_instance(resources, bodies[a]) for a in bodies if kinds[a] == "autoscaling_group"}
    group_header = 52 if scaling else 0
    paths = public_ingress(resources)
    graph = dict(standard=ARCHITECTURE_STANDARD, candidate_sha256=candidate_hash, region=region, nodes=[], edges=[])
    graph["access"] = access(resources, paths)
    root = ET.Element("mxfile", compressed="false", vars=json.dumps(dict(
        architecture_standard=ARCHITECTURE_STANDARD, terraform_sha256=candidate_hash)))
    page = ET.SubElement(root, "diagram", id="architecture", name="AWS Architecture")
    cells = ET.SubElement(ET.SubElement(page, "mxGraphModel", page="0"), "root")
    ET.SubElement(cells, "mxCell", id="0")
    ET.SubElement(cells, "mxCell", id="1", parent="0")
    ET.SubElement(cells, "mxCell", id="details", parent="0", value="Details", visible="0")
    boxes = {"1": (0, 0), "details": (0, 0)}

    def vertex(key, parent, label, x, y, w, h, style, **attrs):
        boxes[key] = x, y, w, h
        px, py = boxes[parent][:2]
        if parent == "details":
            style += "magiDetail=1;"
        cell = ET.SubElement(cells, "mxCell", id=key, parent=parent, value=label,
                             vertex="1", style=style + FONT, **attrs)
        ET.SubElement(cell, "mxGeometry", {"as": "geometry"}, x=str(x-px), y=str(y-py), width=str(w), height=str(h))

    def note(key, value, x, y, width=180):
        if value:
            vertex("info:" + key, "details", str(value), x, y, width, 18,
                   "text;align=center;strokeColor=none;fillColor=none;")

    def frame(key, parent, title, x, y, w, h, extra=""):
        stencil, color, dash = FRAMES[title]
        shape = (f"shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.{stencil};spacingLeft=30;align=left;"
                 if stencil else "shape=rectangle;align=center;")
        if title == "Auto Scaling group":
            shape = "shape=rectangle;align=left;spacingLeft=10;"
        vertex(key, parent, title + extra, x, y, w, h, shape +
               f"strokeColor={color};strokeWidth=1.25;fillColor=none;rounded=0;container=1;"
               f"collapsible=0;pointerEvents=0;verticalAlign=top;dashed={int(bool(dash))};dashPattern={dash};")

    def items(kind):
        return [a for a in bodies if kinds[a] == kind]

    def name(a):
        body = bodies[a]
        if "aws_scheduler_schedule" in resources and kinds[a] != "iam_role":
            return ""
        raw = body.get("tags", {}).get("Name") or (None if a.split(".")[1] + ".name" in defaults
                                                  else body.get("bucket") or body.get("name"))
        return raw if isinstance(raw, str) and not raw.startswith("${") else ""

    unnamed = Counter(k for a, k in kinds.items() if not name(a))
    seen, labels, copies = Counter(), {}, {}

    def duty(role):
        """What the attached policy lets this role do, in a few words. Empty when it is not one of the known ones."""
        for a in items("iam_role_policy_attachment"):
            if (reference(bodies[a]["role"]) == role
                    and bodies[a]["policy_arn"].endswith("/AmazonECSTaskExecutionRolePolicy")):
                return "Role: pull image + logs"
        for a in items("iam_role_policy"):
            if reference(bodies[a]["role"]) == role:
                for q in items("sqs_queue"):
                    if "${"+q+".arn}" in bodies[a]["policy"] and "sqs:ReceiveMessage" in bodies[a]["policy"]:
                        text = "Role: read " + labels.get(q, "queue")
                        return text if len(text) <= 26 else "Role: read queue"
        return ""

    def icon(a, parent, cx, cy):
        original = copies.get(a, a)
        kind = kinds.get(original, "internet")
        service, stencil, color = ICONS[kind]
        large = kind in ("autoscaling_group", "cloudfront_distribution", "instance", "s3_bucket", "dynamodb_table")
        if kind == "lb" and bodies[a]["load_balancer_type"] == "network":
            service, stencil, color = ICONS["network_lb"]
        large |= kind in ("ecs_service", "db_instance", "sqs_queue")
        large |= stencil in {"cloudwatch_2", "sagemaker", "lambda", "bedrock", "ecr", "eventbridge"}
        size = 60 if large else 36
        body = scaling.get(original, bodies.get(original, {}))
        raw = name(original) if body else ""
        label = display(raw) if raw and not items("cloudfront_distribution") else service
        if original in scaling and bodies[original]["desired_capacity"] > 1:
            label += " 2" if a in copies else " 1"
        elif a in copies and kind == "db_instance":
            label += " standby"
        elif a in copies:
            label = labels[original]
        elif kind == "iam_role" and not raw and duty(a):
            label = duty(a)
        elif not raw and unnamed[kind] > 1:
            seen[kind] += 1
            label += f" {seen[kind]}"
        labels[a] = label
        tooltip = raw or service
        if kind == "route_table":
            entries = [bodies[r] for r in items("route") if reference(bodies[r].get("route_table_id")) == a]
            entries.extend(body.get("route", []))
            label += f" ({len(entries)})"
            tooltip = label
            for route in entries:
                destination = route.get("destination_cidr_block") or route.get("cidr_block")
                target = reference(route.get("gateway_id") or route.get("nat_gateway_id"))
                if destination and target in kinds:
                    tooltip += f"\n{destination} → {ICONS[kinds[target]][0]}"
        shape = ("shape=mxgraph.aws4.resourceIcon;strokeColor=#ffffff;resIcon=" if large else "strokeColor=none;shape=")
        vertex(a, parent, label, cx-size//2, cy-size//2, size, size,
               f"{shape}mxgraph.aws4.{stencil};fillColor={color};aspect=fixed;"
               "verticalLabelPosition=bottom;verticalAlign=top;align=center;", tooltip=tooltip)
        details = [service] if raw else []
        if body.get("instance_type"):
            details.append(body["instance_type"])
        disk = body.get("root_block_device", {}).get("volume_size")
        if disk:
            details.append(f"EBS {disk} GiB")
        if body.get("ami") == "${data.aws_ssm_parameter.al2023.value}":
            details.append("Amazon Linux 2023")
        if "count" in body:
            details.append(f"× {body['count']}")
        if details or raw:
            lines = (textwrap.wrap(" · ".join(details), 34) + (textwrap.wrap(raw, 34) if raw != label else []))[:2]
            for i, line in enumerate(lines):
                note(f"{a}:{i}", line, cx-116, cy+size//2+23+i*18, 232)

    def edge(key, source, target, label="", detail=False):
        x, y, w, h = boxes[source]
        tx, ty, tw, th = boxes[target]
        blocked = any(b[0] > x + w and b[0] + b[2] < tx and b[1] < y + h//2 < b[1] + b[3]
                      for a, b in boxes.items() if kinds.get(a, "") in ICONS)
        style = ARROW + FONT + "exitX=1;exitY=0.5;" + ("entryX=0.5;entryY=0;" if blocked else "entryX=0;entryY=0.5;")
        if detail:
            style += "magiDetail=1;"
        cell = ET.SubElement(cells, "mxCell", id=key, parent="details" if detail else "1", value=label,
                             source=source, target=target, edge="1", style=style)
        geometry = ET.SubElement(cell, "mxGeometry", {"as": "geometry"}, relative="1")
        if blocked:
            points = ET.SubElement(geometry, "Array", {"as": "points"})
            for px, py in ((x + w + 60, y + h//2), (x + w + 60, ty - 32), (tx + tw//2, ty - 32)):
                ET.SubElement(points, "mxPoint", x=str(px), y=str(py))

    if items("cloudfront_distribution") and not blueprint:
        cdn, bucket = items("cloudfront_distribution")[0], items("s3_bucket")[0]
        frame("cloud", "1", "AWS Cloud", 130, 20, 520, 236)
        frame("region", "cloud", "Region", 390, 54, 244, 186, ": " + REGIONS.get(region, region))
        kinds["visitor"] = "visitor"
        for key, parent, x, kind in (("visitor", "1", 55, "visitor"), (cdn, "cloud", 260, "cloudfront"),
                                     (bucket, "region", 512, "s3")):
            icon(key, parent, x, 136)
            graph["nodes"].append(dict(id=key, type=kind, parent=parent))
        for src, dst, field in (("visitor", cdn, "default_cache_behavior"), (cdn, bucket, "origin")):
            edge("to:" + dst, src, dst)
            graph["edges"].append({"kind": "traffic", "from": src, "to": dst,
                                   "evidence": dict(terraform_address=cdn, field=field)})
        ET.indent(root)
        return graph, ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"

    routes = {}
    for a in items("route_table_association"):
        for r in items("route"):
            route = bodies[r]
            if route.get("destination_cidr_block") == "0.0.0.0/0" and bodies[a]["route_table_id"] == route["route_table_id"]:
                routes[reference(bodies[a]["subnet_id"])] = (reference(route.get("gateway_id") or route.get("nat_gateway_id")), r)
    parents = {}
    for a, body in bodies.items():
        parent = reference(body.get("subnet_id")) or reference(body.get("vpc_id"))
        if a in scaling:
            parent = reference(scaling[a]["subnet_id"])
        if kinds[a] == "lb":
            parent = reference(body["subnets"][0])
        if kinds[a] == "ecs_service":
            parent = reference(body["network_configuration"]["subnets"][0])
        if kinds[a] == "db_instance":
            parent = reference(bodies[reference(body["db_subnet_group_name"])]["subnet_ids"][0])
        parents[a] = parent if parent in bodies else "region"
        if not blueprint and kinds[a] in ("route", "route_table_association"):
            continue
        kind = {"instance": "ec2", "s3_bucket": "s3"}.get(kinds[a], kinds[a])
        node = dict(id=a, type=kind, parent=parents[a])
        if blueprint:
            node["blueprint"] = True
            for field, value in body.items():
                if field != "depends_on":
                    for v in value if isinstance(value, list) else [value]:
                        if reference(v) in bodies:
                            graph["edges"].append(dict(kind="references", **{"from": a, "to": reference(v)},
                                evidence=dict(terraform_address=a, field=field)))
        elif parent in bodies:
            graph["edges"].append({"kind": "contains", "from": parent, "to": a})
        graph["nodes"].append(node)

    # A private bucket on its own: public access is off, so only people this AWS account lets in can reach it.
    guard = next((a for a in resources.get("aws_s3_bucket_public_access_block", {}).items()
                  if all(a[1].get(flag) is True for flag in PUBLIC_ACCESS_FLAGS)), None)
    if [kinds[a] for a in bodies if kinds[a] in ICONS] == ["s3_bucket"] and guard:
        bucket = items("s3_bucket")[0]
        frame("cloud", "1", "AWS Cloud", 180, 20, 300, 236)
        frame("region", "cloud", "Region", 192, 54, 276, 186, ": " + REGIONS.get(region, region))
        kinds["visitor"] = "visitor"
        icon("visitor", "1", 75, 136)
        cells[-1].set("value", "People with IAM access")
        icon(bucket, "region", 330, 136)
        graph["nodes"].append(dict(id="visitor", type="visitor", parent="1"))
        edge("to:" + bucket, "visitor", bucket)
        arrow = cells[-1]  # Lines sit under the icons.
        cells.remove(arrow)
        cells.insert(next(i for i, c in enumerate(cells) if c.get("id") == "visitor"), arrow)
        graph["edges"].append({"kind": "traffic", "from": "visitor", "to": bucket, "evidence": dict(
            terraform_address="aws_s3_bucket_public_access_block." + guard[0], field="restrict_public_buckets")})
        ET.indent(root)
        return graph, ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"

    if items("scheduler_schedule") and items("lambda_function"):
        # A service target, not a provisioned endpoint. The import is asynchronous.
        fine = bool(items("sagemaker_pipeline"))
        target = "bedrock"
        kinds[target] = "bedrock"
        timer, task = items("scheduler_schedule")[0], items("lambda_function")[0]
        storage, logs = items("s3_bucket")[0], items("cloudwatch_log_group")[0]
        positions = {timer: (120, 310)}
        links = []
        if fine:
            train, registry = items("sagemaker_pipeline")[0], items("sagemaker_model_package_group")[0]
            event, image = items("cloudwatch_event_rule")[0], items("ecr_repository")[0]
            positions.update({image: (120, 125), storage: (320, 125), train: (320, 310),
                              registry: (520, 310), event: (720, 310), task: (920, 310), target: (1120, 310),
                              logs: (1120, 125)})
            links.extend([(timer, train, timer, "target.input"), (image, train, train, "pipeline_definition"),
                          (storage, train, train, "pipeline_definition"), (train, registry, train, "pipeline_definition"),
                          (registry, event, event, "event_pattern"), (event, task, items("cloudwatch_event_target")[0], "arn")])
        else:
            positions.update({storage: (120, 125), task: (340, 310), target: (560, 310), logs: (560, 125)})
            links.extend([(timer, task, timer, "target.arn"), (storage, task, task, "environment.variables.BUCKET")])
        links.extend([(task, target, "aws_iam_role_policy.function", "policy"),
                      (task, logs, "aws_iam_role_policy.function", "policy")])
        width = positions[target][0] + 105
        frame("cloud", "1", "AWS Cloud", 0, 0, width, 430)
        frame("region", "cloud", "Region", 12, 36, width-24, 380, ": N. Virginia (us-east-1)")
        for a, (cx, cy) in positions.items():
            parent = "region"
            if a != target:
                next(n for n in graph["nodes"] if n["id"] == a)["parent"] = parent
            icon(a, parent, cx, cy)
        for i, (src, dst, address, field) in enumerate(links):
            graph["edges"].append({"kind": "traffic", "from": src, "to": dst,
                                   "evidence": dict(terraform_address=address, field=field),
                                   "cell": f"pipeline:{i}", "access": permission(resources, src, dst)})
            edge(f"pipeline:{i}", src, dst)
            cell = cells[-1]
            x, y = positions[src]
            tx, ty = positions[dst]
            style = ARROW + FONT
            if y < ty:
                if x == tx:
                    cell.set("style", style + "exitX=1;exitY=0.5;entryX=0.75;entryY=0;")
                    points = ET.SubElement(cell.find("mxGeometry"), "Array", {"as": "points"})
                    for px, py in ((x+75, y), (x+75, 215), (tx+15, 215)):
                        ET.SubElement(points, "mxPoint", x=str(px), y=str(py))
                else:
                    cell.set("style", style + "exitX=1;exitY=0.5;entryX=0.25;entryY=0;")
                    points = ET.SubElement(cell.find("mxGeometry"), "Array", {"as": "points"})
                    for px, py in ((x+100, y), (x+100, 230), (tx-15, 230)):
                        ET.SubElement(points, "mxPoint", x=str(px), y=str(py))
            elif y > ty:
                cell.set("style", style + "exitX=0.5;exitY=0;entryX=0;entryY=0.5;")
        cells[:] = sorted(cells, key=lambda c: 0 if c.get("parent") in (None, "0") else
                          1 if "exitY=1;" in c.get("style", "") else 2 if "container=1;" in c.get("style", "")
                          else 3 if c.get("edge") else 4)
        ET.indent(root)
        return graph, ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"

    # A service that runs in several subnets, or a database with a standby, is drawn in each of its zones.
    if blueprint:
        for a in items("ecs_service") + items("db_instance") + list(scaling):
            body = bodies[a]
            if a in scaling:
                spread = body["vpc_zone_identifier"][:body["desired_capacity"]]
            elif kinds[a] == "ecs_service":
                count = body.get("desired_count", 1)
                spread = body["network_configuration"]["subnets"][:count if isinstance(count, int) else 1]
            else:
                spread = bodies[reference(body["db_subnet_group_name"])]["subnet_ids"][:2 if body.get("multi_az") else 1]
            for s in map(reference, spread[1:]):
                if s in bodies and parents[s] == parents[parents[a]] and s != parents[a]:
                    key = f"{a}:{s}"
                    copies[key], parents[key] = a, s

    vpcs = items("vpc")
    networks = {v: [s for s in items("subnet") if parents[s] == v] for v in vpcs}
    members = {s: [a for a in [*bodies, *copies] if parents[a] == s and kinds[copies.get(a, a)] in ICONS] for s in items("subnet")}
    for ss in members.values():
        ss.sort(key=lambda a: kinds[copies.get(a, a)] != "lb")
    outside = [a for a in bodies if kinds[a] in ICONS and parents[a] == "region"]
    columns = min(3, len(outside))
    slots = max([1] + list(map(len, members.values())))
    sw = SLOT * slots
    zones = {}
    for v, subnets in networks.items():
        zones[v] = {}
        for i, s in enumerate(subnets):
            z = bodies[s].get("availability_zone") or f"AWS choice {i+1}"
            if z.startswith("${data."):
                z = str(int(z.split("[")[1].split("]")[0])+1)
            zones[v].setdefault(z, []).append(s)
    def is_public(s):
        return kinds.get(routes.get(s, (None,))[0]) == "internet_gateway" or any(p["instance"] in members[s] for p in paths)

    gateway = any(kinds[a] == "internet_gateway" for a in bodies)
    gutter = 132 if gateway else 100  # Room for the gateway label and hidden route tables.
    vw = max([0] + [gutter - 2 - EDGE + max(1, len(ss)) * (sw + 24 + EDGE) for ss in networks.values()])
    head = 26 if blueprint else 44  # Zone titles sit above the VPC.
    tops, below = {}, 32 + head  # VPC positions, and where the next row starts, from the top of the region.
    traffic = []
    if blueprint:
        for a in items("lb_listener"):
            lb = reference(bodies[a]["load_balancer_arn"])
            if not bodies[lb]["internal"]:
                door, route = routes.get(parents[lb], (None, None))
                if kinds.get(door) == "internet_gateway":
                    traffic += [("internet", door, route, "gateway_id"), (door, lb, a, "port")]
                else:
                    traffic.append(("internet", lb, a, "port"))
            for group in scaling:
                if bodies[a]["default_action"]["target_group_arn"] in bodies[group]["target_group_arns"]:
                    traffic.extend((lb, place, group, "target_group_arns")
                                   for place in [group, *(c for c in copies if copies[c] == group)])
            for t in items("lb_target_group_attachment"):
                traffic.append((lb, reference(bodies[t]["target_id"].replace("[count.index]", "")), t, "target_id"))
            for s in items("ecs_service"):
                if "load_balancer" in bodies[s]:
                    traffic += [(lb, s, s, "load_balancer")] + [(lb, c, s, "load_balancer") for c in copies if copies[c] == s]
        for place in items("instance") + items("ecs_service") + list(scaling) + [
                c for c in copies if kinds[copies[c]] in ("ecs_service", "autoscaling_group")]:
            app = copies.get(place, place)
            network = bodies[app].get("network_configuration", {})
            groups = network.get("security_groups", scaling.get(app, bodies[app]).get("vpc_security_group_ids", []))
            for db in items("db_instance"):
                for r in items("security_group_rule"):
                    rule = bodies[r]
                    if (rule["type"] == "ingress" and rule.get("source_security_group_id") in groups
                            and rule["security_group_id"] in bodies[db]["vpc_security_group_ids"]):
                        traffic.append((place, db, r, "source_security_group_id"))
            nat, route = routes.get(parents[place], (None, None))
            if kinds.get(nat) == "nat_gateway":
                traffic.append((place, nat, route, "nat_gateway_id"))
        for nat in items("nat_gateway"):
            igw, route = routes.get(parents[nat], (None, None))
            if kinds.get(igw) == "internet_gateway" and "allocation_id" in bodies[nat]:
                traffic.append((nat, igw, route, "gateway_id"))
    traffic = list({hop[:2]: hop for hop in reversed(traffic)}.values())[::-1]
    internet = any(src == "internet" for src, *_ in traffic)
    lines, gap, column, under = {}, EDGE, {}, set()
    if blueprint:
        for v, areas in zones.items():
            if any(members[s] for s in networks[v]):
                # Zones and rows of subnets that hold nothing stay in the code and out of the picture.
                for ss in areas.values():
                    ss.sort(key=lambda s: not is_public(s))
                used = {k for ss in areas.values() for k, s in enumerate(ss) if members[s]}
                zones[v] = {z: [s for k, s in enumerate(ss) if k in used] for z, ss in areas.items()
                            if any(members[s] for s in ss)}
        # A database and its standby go below the servers sharing their subnet: the copy line then has a row of its own.
        under = {a for ss in members.values() for a in ss if kinds.get(copies.get(a)) == "db_instance" or
                 kinds.get(a) == "db_instance" and a in copies.values()}
        if scaling:
            under.update(items("db_instance"))
        if not any(set(ss) & under and set(ss) - under for ss in members.values()):
            under = set()
        slots = max([1] + [max(len(set(ss) - under), len(set(ss) & under)) for ss in members.values()])
        sw = SLOT * min(slots, 3) + (120 if scaling else 0)
        full = 148 * ((slots+2)//3) + 16
        shift = 3 * ((slots+2)//3)
        vw = gutter - 2 - EDGE + max([1] + [min(3, len(z)) for z in zones.values()]) * (sw + 24 + EDGE)
        for v, areas in list(zones.items()):
            for ss in areas.values():
                ss.sort(key=lambda s: not is_public(s))
            # A row of subnets that holds nothing yet only needs its title.
            rows = [[ss[k] for ss in areas.values() if k < len(ss)] for k in range(max([0] + [len(ss) for ss in areas.values()]))]
            ordered = sorted(areas.items(), key=lambda z: not is_public(z[1][0]))
            # A number only tells unnamed zones apart, so count them in drawing order.
            zones[v] = {str(i+1) if zone.isdigit() else zone: ss for i, (zone, ss) in enumerate(ordered)}
            depth = {s: k for ss in areas.values() for k, s in enumerate(ss)}
            if any(depth.get(parents.get(a), 0) != depth.get(parents.get(b), 0) for a, b, *_ in traffic
                   if parents.get(a) in depth and parents.get(b) in depth):
                gap = LANE
            lines[v] = [(group_header if k else 0) +
                        (2*full-16 if any(set(members[s]) & under for s in row) else full)
                        if any(members[s] for s in row) else EMPTY for k, row in enumerate(rows)]
        # The same resource keeps its column in every zone, so lines in neighbouring zones look alike.
        for v, areas in zones.items():
            for k in range(max([0] + [len(ss) for ss in areas.values()])):
                row = [members[ss[k]] for ss in areas.values() if k < len(ss)]
                same = lambda a: copies.get(a) or (a if kinds[a] in ("lb", "ecs_service", "db_instance") else kinds[a])
                order_of = max(row, key=len) if row else []
                known = [same(a) for a in order_of]
                for ss in row:
                    if len(set(map(same, ss))) == len(ss) and all(same(a) in known for a in ss):
                        for a in ss:
                            column[a] = known.index(same(a))
                for ss in row if any(set(ss) & under for ss in row) else ():
                    for group, start in ((set(ss) - under, 0), (set(ss) & under, shift)):
                        for i, a in enumerate(a for a in ss if a in group):
                            column[a] = start + i
        global_items = sorted((a for a in outside if kinds[a].startswith("iam_")), key=lambda a: kinds[a] != "iam_role")
        written = {g for g in items("cloudwatch_log_group") for t in items("ecs_task_definition")
                   if "${"+g+"." in bodies[t]["container_definitions"]}
        hidden = [a for a in outside if kinds[a] == "eip" or kinds[a] == "cloudwatch_log_group" and a not in written]
        outside = [a for a in outside if a not in global_items + hidden]
        columns = min(3, len(outside))
    bands = {}
    for v in vpcs:
        tops[v] = below
        bands[v] = (sum(lines[v]) + gap*(len(lines[v])-1) + 50) if blueprint else TALL + 46
        repeat = max(1, (len(zones[v])+2)//3) if blueprint else 1
        below += (bands[v] + 50) * repeat - 32 + EDGE + head
    if vpcs:
        below -= head
        if gateway and blueprint:
            below = max(below, tops[vpcs[-1]] + 150)
    extra = (len(outside)+2)//3
    icons_at = below + 12 if vpcs else 38
    rh = max(150, icons_at + 148*extra) if extra or not vpcs else below
    lead = 62 if gateway else EDGE
    ch = rh + 34 + EDGE
    cw = max(vw + lead + 3*EDGE if vpcs else 0, columns*SLOT + 40, 420)
    left = 120 if paths or internet else 20
    if blueprint:
        cw = max(cw, min(4, len(global_items))*150 + 40)
        across = (cw-40)//150
        ch += ((len(global_items)+across-1)//across)*76
    frame("cloud", "1", "AWS Cloud", left, 20, cw, ch)
    place = REGIONS.get(region, region)
    frame("region", "cloud", "Region", left+EDGE, 54, cw-2*EDGE, rh, f": {place}" if place else "")
    if region != place:
        note("region", region, left+230, 56, 130)
    for i, v in enumerate(vpcs):
        if blueprint:
            x, y = left+EDGE+lead, 54+tops[v]
            band, repeat = bands[v]+50, max(1, (len(zones[v])+2)//3)
            frame(v, "region", "VPC", x, y, vw, band*repeat-50+4)
            note(v, bodies[v].get("cidr_block"), x+58, y+2, 90)
            for j, (zone, subnets) in enumerate(zones[v].items()):
                sx = x+gutter+(j%3)*(sw+24+EDGE)
                top = y+(j//3)*band
                frame("zone:"+subnets[0], "region", "Availability Zone", sx-12, top-26, sw+24, bands[v]+40, ": "+zone)
                sy = top+34
                for k, s in enumerate(subnets):
                    height = lines[v][k]
                    # An empty subnet beside a used one only shows in Details.
                    frame(s, v if members[s] or not any(members[n] for n in networks[v]) else "details",
                          "Public subnet" if is_public(s) else "Private subnet", sx, sy, sw, height)
                    note(s, bodies[s].get("cidr_block"), sx+124, sy+2, 106)
                    for pos, a in enumerate(members[s]):
                        pos = column.get(a, pos)
                        cx, cy = sx+SLOT//2+(pos%3)*SLOT, sy+CENTER+(pos//3)*148
                        if scaling:
                            cx += 60
                            cy += group_header if k else 0
                        original = copies.get(a, a)
                        body = scaling.get(original, bodies[original])
                        groups = body.get("network_configuration", body)
                        for idx, gid in enumerate(groups.get("security_groups", groups.get("vpc_security_group_ids", []))):
                            frame(reference(gid)+":"+a, "details", "Security group", cx-112+idx*4, cy-50+idx*4,
                                  224-idx*8, 138-idx*8)
                        icon(a, s, cx, cy)
                    sy += height+gap
            for a in scaling:
                group = bodies[a]
                low, high = group["min_size"], group["max_size"]
                used = sorted(boxes[reference(s)] for s in group["vpc_zone_identifier"][:group["desired_capacity"]])
                first, second = used[0], used[-1]
                title = f": {low}" + (f"–{high}" if high != low else "")
                frame("group:"+a, v, "Auto Scaling group", first[0]+12, first[1]+28,
                      second[0]-first[0]+sw-24, 178, title)
            for a in items("internet_gateway"):
                if parents[a] == v:
                    icon(a, v, x, y+34+CENTER)
            continue
        x, y = left+EDGE+lead, 54+tops[v]
        frame(v, "region", "VPC", x, y, vw, bands[v])
        note(v, bodies[v].get("cidr_block"), x+58, y+2, 90)
        for j, s in enumerate(networks[v]):
            sx = x+gutter+j*(sw+24+EDGE)
            frame("zone:"+s, "region", "Availability Zone", sx-12, y-44, sw+24, bands[v]+58)
            note("zone:"+s, bodies[s].get("availability_zone") or "chosen by AWS", sx+sw//2-90, y-24)
            public = bodies[s].get("map_public_ip_on_launch") or any(p["instance"] in members[s] for p in paths)
            frame(s, v, "Public subnet" if public else "Private subnet", sx, y+34, sw, TALL)
            note(s, bodies[s].get("cidr_block"), sx+124, y+36, 106)
            for n, a in enumerate(members[s]):
                cx, cy = sx+SLOT//2+n*SLOT, y+34+CENTER
                groups = [reference(g) for g in bodies[a].get("vpc_security_group_ids", []) if reference(g) in bodies]
                for k, g in enumerate(groups):
                    key = g if g not in boxes else g+":"+a
                    ports = ", ".join(str(r.get("from_port")) for r in bodies[g].get("ingress", []))
                    frame(key, "details", "Security group", cx-112+k*4, y+54+k*4, 224-k*8, 138-k*8, ": "+ports if ports else "")
                icon(a, s, cx, cy)
        for j, a in enumerate(a for a in items("internet_gateway") if parents[a] == v):
            icon(a, v, x, y+34+CENTER+j*80)
        for j, a in enumerate(a for a in items("route_table") if parents[a] == v):
            icon(a, "details", x+gutter-58, y+34+126-j*76)
    for i, a in enumerate(outside):
        icon(a, "region", left+cw//2+(2*(i%3)-columns+1)*(SLOT//2), 54+icons_at+44+(i//3)*148)
    if blueprint:
        for i, a in enumerate(global_items):
            icon(a, "details", left+95+(i%across)*150, 54+rh+30+(i//across)*76)
        for i, a in enumerate(hidden):
            icon(a, "details", left+EDGE+lead+84, (54+tops[vpcs[0]]+34+CENTER if vpcs else 100)+70+i*62)
        for a, vm in scaling.items():
            profile = reference(vm["iam_instance_profile"])
            if not profile:
                continue
            role = reference(bodies[profile]["role"])
            traffic.append((a, role, profile, "role"))
            for policy in items("iam_role_policy"):
                if reference(bodies[policy]["role"]) != role:
                    continue
                for target in items("s3_bucket") + items("sqs_queue"):
                    if "${"+target+".arn}" in bodies[policy]["policy"]:
                        traffic.extend((place, target, policy, "policy")
                                       for place in [a, *(c for c in copies if copies[c] == a)])
        for a in items("ecs_service"):
            task = reference(bodies[a]["task_definition"])
            for q in items("cloudwatch_log_group"):
                if "${"+q+"." in bodies[task]["container_definitions"]:
                    traffic += [(c, q, task, "container_definitions") for c in [a, *(c for c in copies if copies[c] == a)]]
            for q in items("sqs_queue"):
                if "${"+q+".url}" in bodies[task]["container_definitions"]:
                    traffic += [(c, q, task, "container_definitions") for c in [a, *(c for c in copies if copies[c] == a)]]
    for key, a in copies.items():
        if kinds[a] == "db_instance":
            traffic.append((a, key, a, "multi_az"))
    if internet and not paths:
        graph["nodes"].append(dict(id="internet", type="internet", parent="1"))
        first = next(target for source, target, *_ in traffic if source == "internet")
        icon("internet", "1", 55, boxes[first][1]+18)
    def siblings(a):
        original = copies.get(a, a)
        return [original, *(c for c in copies if copies[c] == original)]

    def covered(a, target):
        """Another icon stands between this one and the target's row."""
        x, y, w, h = boxes[a]
        return any(kinds.get(copies.get(k, k)) in ICONS and k not in (a, target) and parents.get(k) not in (None, "region")
                   and b[0] <= x+w//2 <= b[0]+b[2] and y+h < b[1] < boxes[target][1] for k, b in boxes.items())

    for i, (source, target, address, field) in enumerate(traffic):
        graph["edges"].append({"kind": "traffic", "from": source, "to": target,
                               "evidence": dict(terraform_address=address, field=field), "cell": f"app:{i}",
                               "access": permission(resources, copies.get(source, source), copies.get(target, target))})
        # Written once, on the way in. Lines to a database carry no word: it would sit on a frame or a bend.
        protocol = "" if source in copies or target.startswith("aws_db_instance.") else bodies[address].get("protocol", "").upper()
        edge(f"app:{i}", source, target, protocol, detail=kinds.get(target) == "iam_role")
        cell = cells[-1]
        geometry = cell.find("mxGeometry")
        geometry.clear()
        geometry.attrib.update({"as": "geometry", "relative": "1"})
        points = ET.SubElement(geometry, "Array", {"as": "points"})
        x, y, w, h = boxes[source]
        tx, ty, tw, th = boxes[target]
        level = y+h//2 == ty+th//2
        sx, ex = x+w//2, tx+tw//2
        if kinds.get(target) == "iam_role":
            cell.set("style", ARROW.replace("endArrow=open", "endArrow=none").replace("dashed=0", "dashed=1")
                     + FONT + "magiDetail=1;exitX=0;exitY=0.5;entryX=0.5;entryY=0;")
            ET.SubElement(points, "mxPoint", x=str(ex), y=str(y+h//2))
            continue
        if copies.get(target) == source:
            cell.set("value", "Sync replication")
            if scaling:
                geometry.set("x", "-0.52")  # Keep the label inside the primary database's subnet.
            cell.set("style", ARROW.replace("dashed=0", "dashed=1") + FONT + "exitX=1;exitY=0.5;entryX=0;entryY=0.5;")
            continue
        # Several sources on one row join a shared line instead of each drawing its own.
        shared = kinds.get(target) == "internet_gateway" and sum(
            hop[1] == target and hop[0] != "internet" and boxes[hop[0]][1] == y for hop in traffic) > 1
        if not shared and level and abs(ex-sx) <= SLOT+EDGE+80 or source == "internet" or not shared and target.startswith("aws_internet_gateway") and level and abs(ex-sx) < 500:
            right = ex > sx
            cell.set("style", ARROW + FONT + f"exitX={int(right)};exitY=0.5;entryX={int(not right)};entryY=0.5;")
            continue
        # Arrows from one icon share a trunk and branch in the lane. Upward ones keep to their own
        # column and lane, so requests and replies to a gateway never run on top of each other.
        middle, target_middle = y+h//2, ty+th//2
        if abs(middle-target_middle) < 80:
            right = ex > sx
            into, out_at, in_at = right, 0.25, 0.25
            start, end = (x+w+30, tx-44) if right else (x-30, tx+tw+44)
            lane = min(middle, target_middle)-40
            if kinds.get(target) == "internet_gateway":
                cell.set("style", ARROW + FONT + "exitX=0.5;exitY=0;entryX=0.85;entryY=0.14;entryPerimeter=0;")
                beside = tx + tw*0.85  # The gateway sits on the VPC border, so come down next to that line.
                for px, py in [(sx, lane), (beside, lane)]:
                    ET.SubElement(points, "mxPoint", x=str(px), y=str(py))
                continue
        elif ty > y and any(covered(k, target) for k in siblings(source)):
            # An icon stands below: leave from the side and pass beside its label.
            lane, side = target_middle - 52, sx+74
            cell.set("style", ARROW + FONT + "exitX=1;exitY=0.75;entryX=0.5;entryY=0;")
            for px, py in [(side, y+round(h*0.75)), (side, lane), (ex, lane)]:
                ET.SubElement(points, "mxPoint", x=str(px), y=str(py))
            continue
        elif ty > y:
            # Straight down. The icon's label floats on the line.
            lane = target_middle - (52 if parents.get(target) == "region" or target in under and slots <= 3 else CENTER+LANE//2+7)
            if copies.get(target, target) in scaling:
                lane -= group_header
            cell.set("style", ARROW + FONT + "exitX=0.5;exitY=1;entryX=0.5;entryY=0;")
            for px in (sx, ex) if abs(ex-sx) > 2 else ():
                ET.SubElement(points, "mxPoint", x=str(px), y=str(lane))
            continue
        else:
            # Across, then straight up to just below the target's label: a single bend.
            def clear(x1, y1, x2, y2):
                return not any(kinds.get(copies.get(k, k)) in ICONS and k not in (source, target)
                               and min(x1, x2) < b[0]+b[2] and b[0] < max(x1, x2)+1
                               and min(y1, y2) < b[1]+b[3]+20 and b[1] < max(y1, y2)+1 for k, b in boxes.items())
            low = 1 + 22/th
            up = f"entryX=0.5;entryY={low:.4f};entryPerimeter=0;"
            if abs(ex-sx) < 3:
                cell.set("style", ARROW + FONT + "exitX=0.5;exitY=0;" + up)
                continue
            if clear(sx, middle, ex, middle) and clear(ex, middle, ex, ty+th+24):
                cell.set("style", ARROW + FONT + f"exitX={int(ex > sx)};exitY=0.5;" + up)
                ET.SubElement(points, "mxPoint", x=str(ex), y=str(middle))
                continue
            # Something stands in the way: use the lane between the rows.
            side = sx+74 if ex > sx else sx-74
            lane = middle-CENTER-LANE//2+7
            cell.set("style", ARROW + FONT + f"exitX={int(ex > sx)};exitY=0.75;" + up)
            for px, py in [(side, y+round(h*0.75)), (side, lane), (ex, lane)]:
                ET.SubElement(points, "mxPoint", x=str(px), y=str(py))
            continue
        cell.set("style", ARROW + FONT + f"exitX={int(right)};exitY={out_at};entryX={int(not into)};entryY={in_at};")
        leave, arrive = y+round(h*out_at), ty+round(th*in_at)
        for px, py in [(start, leave), (start, lane), (end, lane), (end, arrive)]:
            ET.SubElement(points, "mxPoint", x=str(px), y=str(py))

    for a in items("route_table_association"):
        s, t = (reference(bodies[a].get(f)) for f in ("subnet_id", "route_table_id"))
        if s in boxes and t in boxes and not blueprint:
            graph["edges"].append({"kind": "route_association", "from": s, "to": t,
                "evidence": dict(terraform_address=a, field="subnet_id, route_table_id")})
            edge(a, s, t, detail=True)
            cells[-1].set("style", ARROW + FONT + "magiDetail=1;exitX=0;exitY=0.768293;entryX=1;entryY=0.5;")
    if paths:
        graph["nodes"].append(dict(id="internet", type="internet", parent="1"))
        graph["traffic_assumptions"] = ["Configuration inference only; no runtime probe."]
        icon("internet", "1", 55, boxes[paths[0]["gateway"]][1]+18)
        # Several paths can share a hop. Draw it once with every protocol and port it carries.
        hops = {}
        for path in paths:
            for j, pair in enumerate([("internet", path["gateway"]), (path["gateway"], path["instance"])]):
                hops.setdefault((j, *pair), []).append(path)
        drawn = Counter()
        for (j, source, target), carried in hops.items():
            words = [path["label"].split() for path in carried]
            label = "" if j else " / ".join(sorted({w[0] for w in words}))
            key = f"traffic:{drawn[j]}:{j}"
            drawn[j] += 1
            edge(key, source, target, label)
            graph["edges"].append({"kind": "traffic", "from": source, "to": target,
                "direction": "request", "label": label, "cell": key, "access": None,
                "evidence": [item for path in carried for item in path["evidence"]]})
            x, y, w, h = boxes[source]
            mid = (x+w+boxes[target][0])//2
            # Hops from one gateway share their first stretch, so its number appears once.
            if drawn[j] == 1:
                vertex("step:"+key, "details", str(j+1), mid-11, y+h//2-42, 22, 22,
                       "ellipse;fillColor=#ffffff;strokeColor=#232F3E;fontStyle=1;")
            if not j:
                note("port:"+key, ", ".join(sorted({w[1] for w in words})), mid-40, y+h//2+10, 80)

    def order(cell):
        if "container=1;" in cell.get("style", ""):
            w, h = boxes[cell.get("id")][2:]
            return 1, -w*h
        # Downward lines go under the transparent frames so icon labels stay on top of them.
        return (0 if cell.get("parent") in (None, "0") else (0.5 if "exitY=1;" in cell.get("style") else 2) if cell.get("edge") else 3), 0

    cells[:] = sorted(cells, key=order)
    ET.indent(root)
    return graph, ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def diagram(doc, candidate_hash, *, blueprint=False, defaults=()):
    with activity.step("Draw", "draw", "architecture.drawio") as seen:
        graph, xml = _layout(doc, candidate_hash, blueprint, defaults)
        problems = facts(doc, graph, xml)
        if problems:
            raise ValueError("Diagram differs from accepted Terraform: " + problems[0])
        seen.update(nodes=len(graph["nodes"]), links=len(graph["edges"]))
    return graph, xml
