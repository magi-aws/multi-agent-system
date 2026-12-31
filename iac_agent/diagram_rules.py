"""Rules from docs/diagram-standard.md that a machine can prove, read back from the serialized file."""

import itertools
import re
import xml.etree.ElementTree as ET

FRAMES = {
    "AWS Cloud": ("group_aws_cloud_alt", "#232F3E", ""),
    "Region": ("group_region", "#00A4A6", "1 3"),
    "Availability Zone": ("", "#00A4A6", "5 4"),
    "VPC": ("group_vpc2", "#8C4FFF", ""),
    "Public subnet": ("group_security_group", "#7AA116", ""),
    "Private subnet": ("group_security_group", "#00A4A6", ""),
    "Auto Scaling group": ("", "#ED7100", "5 4"),
    "Security group": ("", "#DD344C", ""),
}
ICONS = {
    "scheduler_schedule": ("EventBridge Scheduler", "eventbridge", "#E7157B"),
    "cloudwatch_event_rule": ("EventBridge Rule", "eventbridge", "#E7157B"),
    "sagemaker_pipeline": ("SageMaker Pipelines", "sagemaker", "#01A88D"),
    "sagemaker_model_package_group": ("Model Registry", "sagemaker", "#01A88D"),
    "lambda_function": ("AWS Lambda", "lambda", "#ED7100"),
    "ecr_repository": ("Amazon ECR", "ecr", "#ED7100"),
    "bedrock": ("Amazon Bedrock", "bedrock", "#01A88D"),
    "network_lb": ("Network Load Balancer", "network_load_balancer", "#8C4FFF"),
    "lb": ("Load balancer", "application_load_balancer", "#8C4FFF"),
    "ecs_service": ("Amazon ECS", "ecs", "#ED7100"),
    "db_instance": ("Amazon RDS", "rds", "#3B48CC"),
    "sqs_queue": ("Amazon SQS", "sqs", "#E7157B"),
    "cloudwatch_log_group": ("CloudWatch Logs", "cloudwatch_2", "#E7157B"),
    "cloudwatch_metric_alarm": ("CloudWatch alarm", "alarm", "#E7157B"),
    "cloudfront_distribution": ("Amazon CloudFront", "cloudfront", "#8C4FFF"),
    "visitor": ("Visitor", "user", "#232F3E"),
    "autoscaling_group": ("Amazon EC2", "ec2", "#ED7100"),
    "instance": ("Amazon EC2", "ec2", "#ED7100"),
    "s3_bucket": ("Amazon S3", "s3", "#7AA116"),
    "dynamodb_table": ("Amazon DynamoDB", "dynamodb", "#3B48CC"),
    "internet": ("Internet", "internet", "#232F3E"),
    "internet_gateway": ("Internet gateway", "internet_gateway", "#8C4FFF"),
    "nat_gateway": ("NAT gateway", "nat_gateway", "#8C4FFF"),
    "route_table": ("Route table", "router", "#8C4FFF"),
    "eip": ("Elastic IP", "elastic_ip_address", "#8C4FFF"),
    "iam_role": ("IAM role", "role", "#DD344C"),
    "iam_policy": ("IAM policy", "policy", "#DD344C"),
    "iam_role_policy": ("IAM role policy", "policy", "#DD344C"),
    "iam_instance_profile": ("Instance profile", "role", "#DD344C"),
}
TEXT = {"fontFamily": "Arial", "fontSize": "12", "labelBackgroundColor": "#ffffff", "html": "0"}
LINE = {"edgeStyle": "orthogonalEdgeStyle", "strokeWidth": "1.25", "startArrow": "none", "endArrow": "open", "dashed": "0"}


def read(xml):
    cells = {}
    for cell in ET.fromstring(xml).iter("mxCell"):
        item = dict(cell.attrib, order=len(cells))
        item["style"] = dict(p.partition("=")[::2] for p in cell.get("style", "").split(";") if p)
        geometry = cell.find("mxGeometry")
        if cell.get("vertex"):
            item["box"] = [float(geometry.get(k)) for k in ("x", "y", "width", "height")]
        elif cell.get("edge"):
            item["points"] = [(float(p.get("x")), float(p.get("y"))) for p in geometry.iter("mxPoint")]
        cells[cell.get("id")] = item
    for item in cells.values():
        if "box" in item:
            parent = cells.get(item["parent"])
            while parent:
                x, y = parent.get("box", (0, 0))[:2]
                item.setdefault("offset", [0, 0])
                item["offset"][0] += x
                item["offset"][1] += y
                parent = cells.get(parent.get("parent"))
    for item in cells.values():
        if "box" in item:
            x, y, w, h = item["box"]
            item["abs"] = (x + item["offset"][0], y + item["offset"][1], w, h)
    return cells


def facts(doc, graph, xml):
    """Every icon is in the accepted code and every arrow has evidence there."""
    cells = read(xml)
    known = {f"{kind}.{name}" for kind, rows in doc["resource"].items() for name in rows}
    problems = [f"{n['id']} is not in the code" for n in graph["nodes"] if n["id"] in cells and n["id"] not in known | {"internet", "visitor"}]
    problems += [f"{k} is not in the code" for k in cells if k.startswith("aws_") and k.split(":")[0] not in known]
    if "bedrock" in cells:
        policy = doc["resource"].get("aws_iam_role_policy", {}).get("function", {}).get("policy", "")
        if not any(a in policy for a in ("bedrock:InvokeModel", "bedrock:CreateModelImportJob")):
            problems.append("Bedrock target lacks a grant")
    for name, group in doc["resource"].get("aws_autoscaling_group", {}).items():
        address = "aws_autoscaling_group." + name
        frame = cells.get("group:" + address, {})
        low, high = group["min_size"], group["max_size"]
        title = f"Auto Scaling group: {low}" + (f"–{high}" if low != high else "")
        servers = [c for k, c in cells.items() if k.split(":")[0] == address]
        subnets = {s[2:-4] for s in group["vpc_zone_identifier"][:group["desired_capacity"]]}
        if (frame.get("value") != title or len(servers) != len(subnets)
                or {c["parent"] for c in servers} != subnets):
            problems.append(address + " capacity")
        for edge in graph["edges"]:
            if edge["kind"] == "traffic" and edge["to"].split(":")[0] == address:
                if not any(l["load_balancer_arn"] == "${" + edge["from"] + ".arn}" and
                           l["default_action"]["target_group_arn"] in group["target_group_arns"]
                           for l in doc["resource"].get("aws_lb_listener", {}).values()):
                    problems.append(address + " target group")
    pairs = {(e["from"], e["to"]) for e in graph["edges"] if e.get("evidence")}
    problems += [f"{k} has no evidence" for k, c in cells.items()
                 if c.get("edge") and (c.get("source"), c.get("target")) not in pairs]
    return problems


def overlap(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def label_box(cell):
    x, y, w, h = cell["abs"]
    if cell["id"].startswith("info:"):
        size = min(w, 6.8 * len(cell["value"]))
        return x + (w - size) / 2, y, size, h
    size = 6.8 * len(cell["value"])
    return x + w / 2 - size / 2, y + h + 4, size, 16


def segments(cell, cells):
    x, y, w, h = cells[cell["source"]]["abs"]
    tx, ty, tw, th = cells[cell["target"]]["abs"]
    style = cell["style"]
    start = x + w * float(style["exitX"]), y + h * float(style["exitY"])
    end = tx + tw * float(style["entryX"]), ty + th * float(style["entryY"])
    middle = (start[0] + end[0]) / 2
    path = [start, *(cell["points"] or [(middle, start[1]), (middle, end[1])]), end]
    return [(min(a[0], b[0]), min(a[1], b[1]), abs(a[0] - b[0]) or .1, abs(a[1] - b[1]) or .1) for a, b in zip(path, path[1:])]


def layout(xml):
    """Drawing rules. Used by tests; an ugly picture must not cost a user their Terraform."""
    cells = read(xml)
    problems = []

    def need(condition, rule, cell):
        if not condition:
            problems.append(f"rule {rule}: {cell['id']}")

    def has(cell, wanted):
        return all(cell["style"].get(k) == v for k, v in wanted.items())

    boxes = [c for c in cells.values() if "abs" in c]
    frames = {c["id"]: c for c in boxes if c["style"].get("container") == "1"}
    icons = {c["id"]: c for c in boxes if c["style"].get("verticalLabelPosition") or "mxgraph.aws4" in str(c["style"]) and c["id"] not in frames}
    hidden = lambda c: c["parent"] == "details"
    need(cells["details"].get("visible") == "0", 26, cells["details"])
    need("vpc" not in icons, 6, cells["cloud"])

    for c in frames.values():
        title = c["value"].split(":")[0]
        if title not in FRAMES:
            need(False, 13, c)
            continue
        stencil, color, dash = FRAMES[title]
        need(has(c, {"strokeColor": color, "strokeWidth": "1.25", "fillColor": "none", "dashed": str(int(bool(dash)))} | TEXT), 8, c)
        need(c["style"].get("grIcon", "") == ("mxgraph.aws4." + stencil if stencil else ""), 3, c)
        need(c["parent"] in {"AWS Cloud": ["1"], "Region": ["cloud"], "Security group": ["details"]}.get(title, frames)
             or hidden(c) and title.endswith(" subnet"), 5, c)
        need(title != "Security group" or hidden(c), 10, c)
        outer = frames.get(c["parent"])
        if outer:
            need(outer["value"].split(":")[0] == {"Region": "AWS Cloud", "VPC": "Region", "Availability Zone": "Region"}.get(title, "VPC"), 5, c)
            x, y, w, h = c["abs"]
            ox, oy, ow, oh = outer["abs"]
            need(x - ox >= 5 and y - oy >= 5 and ox + ow - x - w >= 5 and oy + oh - y - h >= 5, 9, c)
        if title == "Auto Scaling group":
            private = [f for f in frames.values() if f["value"] == "Private subnet" and overlap(f["abs"], c["abs"])]
            need(len(private) == (1 if re.search(r": 1\b", c["value"]) else 2), 5, c)
            for icon in icons.values():
                if overlap(icon["abs"], c["abs"]):
                    need(icon["parent"] in {f["id"] for f in private} and
                         icon["style"].get("resIcon") == "mxgraph.aws4.ec2", 6, icon)
        if title == "Availability Zone":
            inner = [f for f in frames.values() if f["value"].endswith(" subnet") and overlap(f["abs"], c["abs"])]
            need(bool(inner) and all(c["abs"][0] < f["abs"][0] and f["abs"][0]+f["abs"][2] < c["abs"][0]+c["abs"][2] for f in inner), 5, c)
            for f in inner:
                if hidden(f):
                    continue
                vpc = frames[f["parent"]]["abs"]
                need(c["abs"][1] < vpc[1] and c["abs"][1] + c["abs"][3] > vpc[1] + vpc[3], 5, c)
    subnets = [f["abs"] for f in frames.values() if f["value"].endswith(" subnet")]
    need(len({s[2] for s in subnets}) < 2 and len({(s[1], s[3]) for s in subnets}) == len({s[1] for s in subnets}), 5, cells["cloud"])

    large = {"sagemaker", "lambda", "bedrock", "ecr", "eventbridge", "ec2", "s3", "dynamodb", "ecs", "sqs", "rds", "cloudwatch_2"}
    looks = {(stencil, color) for _, stencil, color in ICONS.values()}
    for c in icons.values():
        style = c["style"]
        stencil = (style.get("resIcon") or style.get("shape", "")).removeprefix("mxgraph.aws4.")
        need((stencil, style.get("fillColor")) in looks, 3, c)
        size = 60 if stencil in large else 36
        need(c["abs"][2:] == (size, size), 11, c)
        need(has(c, TEXT), 12, c)
        need(0 < len(c["value"]) <= 26 and "\n" not in c["value"], 14, c)
        need(has(c, {"verticalLabelPosition": "bottom", "verticalAlign": "top", "align": "center"}), 14, c)
        parent = frames.get(c["parent"], {}).get("value", c["parent"])
        if stencil in ("role", "policy"):
            need(not overlap(c["abs"], frames["region"]["abs"]) and overlap(c["abs"], frames["cloud"]["abs"]), 6, c)
        elif stencil in ("s3", "dynamodb"):
            need(parent.startswith("Region"), 6, c)
        if stencil == "internet":
            need(parent == "1" and c["abs"][0] + c["abs"][2] < frames["cloud"]["abs"][0], 6, c)
        if stencil == "internet_gateway" and parent == "VPC":
            need(c["abs"][0] + 18 == frames[c["parent"]]["abs"][0], 7, c)

    edges = [c for c in cells.values() if c.get("edge")]
    for c in edges:
        role = c["target"].startswith("aws_iam_role.")
        copy = c["target"].startswith(c["source"] + ":")  # A database keeping its own standby up to date.
        need(has(c, {**LINE, "endArrow": "none", "dashed": "1"} if role else {**LINE, "dashed": "1"} if copy else LINE), 16, c)
        need(c["style"].get("entryY") != "1", 14, c)
        need(set(c["value"].split(" / ")) <= ({"Sync replication"} if copy else {"", "HTTP", "HTTPS", "TCP", "UDP"}), 19, c)
        lines = segments(c, cells)
        # An arrow may cross a frame but must not run along its border.
        for x, y, w, h in () if hidden(c) else lines:
            for f in frames.values():
                fx, fy, fw, fh = f["abs"]
                if f["value"].startswith("Auto Scaling group:"):
                    need(not overlap((x, y, w, h), (fx+10, fy, 6.6*len(f["value"]), 20)), 15, c)
                need(hidden(f) or not (w < 1 < h and min(abs(x-fx), abs(x-fx-fw)) < 3 and y < fy+fh and fy < y+h
                                       or h < 1 < w and min(abs(y-fy), abs(y-fy-fh)) < 3 and x < fx+fw and fx < x+w), 18, c)
        for other in icons.values():
            if other["id"] in (c["source"], c["target"]) or hidden(other) and not hidden(c):
                continue
            need(not any(overlap(line, other["abs"]) or overlap(line, label_box(other)) for line in lines), 18, c)
    for c in boxes:
        plain = c["id"] not in frames and c["id"] not in icons
        need(not plain or hidden(c), 23, c)

    labels = [c for c in boxes if c["value"] and (c["id"] in icons or c["id"].startswith("info:"))]
    for a, b in itertools.combinations(labels, 2):
        need(not overlap(label_box(a), label_box(b)), 15, b)
    for a in labels:
        for b in icons.values():
            need(a is b or not overlap(label_box(a), b["abs"]), 15, a)
    for a, b in itertools.combinations(icons.values(), 2):
        need(not overlap(a["abs"], b["abs"]), 15, b)

    rank = lambda c: 1 if c["id"] in frames else 3 if not c.get("edge") else 0 if c["style"].get("exitY") == "1" else 2
    drawn = sorted((c for c in cells.values() if "abs" in c or c.get("edge")), key=lambda c: c["order"])
    ranks = [rank(c) for c in drawn]
    areas = [c["abs"][2] * c["abs"][3] for c in drawn if c["id"] in frames]
    need(ranks == sorted(ranks) and areas == sorted(areas, reverse=True), 25, cells["cloud"])
    return problems
