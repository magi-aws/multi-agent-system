"""Editable diagrams from the accepted Terraform document. Coordinates in canvas pixels."""

from collections import Counter
import json
import re
import textwrap
import xml.etree.ElementTree as ET

from .catalog import REGIONS
from .diagram_rules import FRAMES, ICONS, facts
from .traffic import public_ingress

ARCHITECTURE_STANDARD = "magi-aws.drawio.v2"
FONT = "fontFamily=Arial;fontSize=12;fontColor=#232F3E;labelBackgroundColor=#ffffff;html=0;"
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


def _layout(doc, candidate_hash, blueprint, defaults):
    resources = doc["resource"]
    region = doc.get("provider", {}).get("aws", {}).get("region", "")
    bodies = {f"{kind}.{key}": body for kind, rows in resources.items()
              if not kind.startswith("aws_s3_bucket_") and (blueprint or not kind.startswith("aws_iam_"))
              for key, body in rows.items()}
    kinds = {a: a.split(".")[0][4:] for a in bodies}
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
        vertex(key, parent, title + extra, x, y, w, h, shape +
               f"strokeColor={color};strokeWidth=1.25;fillColor=none;rounded=0;container=1;"
               f"collapsible=0;pointerEvents=0;verticalAlign=top;dashed={int(bool(dash))};dashPattern={dash};")

    def items(kind):
        return [a for a in bodies if kinds[a] == kind]

    def name(a):
        body = bodies[a]
        raw = body.get("tags", {}).get("Name") or (None if a.split(".")[1] + ".name" in defaults
                                                  else body.get("bucket") or body.get("name"))
        return raw if isinstance(raw, str) and not raw.startswith("${") else ""

    unnamed = Counter(k for a, k in kinds.items() if not name(a))
    seen = Counter()

    def icon(a, parent, cx, cy):
        kind = kinds.get(a, "internet")
        service, stencil, color = ICONS[kind]
        large = kind in ("cloudfront_distribution", "instance", "s3_bucket", "dynamodb_table")
        size = 60 if large else 36
        body = bodies.get(a, {})
        raw = name(a) if body else ""
        label = display(raw) if raw and not items("cloudfront_distribution") else service
        if not raw and unnamed[kind] > 1:
            seen[kind] += 1
            label += f" {seen[kind]}"
        shape = ("shape=mxgraph.aws4.resourceIcon;strokeColor=#ffffff;resIcon=" if large else "strokeColor=none;shape=")
        vertex(a, parent, label, cx-size//2, cy-size//2, size, size,
               f"{shape}mxgraph.aws4.{stencil};fillColor={color};aspect=fixed;"
               "verticalLabelPosition=bottom;verticalAlign=top;align=center;", tooltip=raw or service)
        details = [service] if raw else []
        if body.get("instance_type"):
            details.append(body["instance_type"])
        disk = body.get("root_block_device", {}).get("volume_size")
        if disk:
            details.append(f"Amazon EBS {disk} GiB")
        if body.get("ami") == "${data.aws_ssm_parameter.al2023.value}":
            details.append("Amazon Linux 2023")
        if "count" in body:
            details.append(f"× {body['count']}")
        if details or raw:
            lines = textwrap.wrap(" · ".join(details), 40) + textwrap.wrap(raw, 36)
            for i, line in enumerate(lines):
                note(f"{a}:{i}", line, cx-145, cy+size//2+23+i*18, 290)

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
        frame("cloud", "1", "AWS Cloud", 180, 20, 650, 300)
        frame("region", "cloud", "Region", 480, 60, 330, 240, ": " + REGIONS.get(region, region))
        kinds["visitor"] = "visitor"
        for key, parent, x, kind in (("visitor", "1", 70, "visitor"), (cdn, "cloud", 330, "cloudfront"),
                                     (bucket, "region", 645, "s3")):
            icon(key, parent, x, 165)
            graph["nodes"].append(dict(id=key, type=kind, parent=parent))
        for src, dst, field in (("visitor", cdn, "default_cache_behavior"), (cdn, bucket, "origin")):
            edge("to:" + dst, src, dst)
            graph["edges"].append({"kind": "traffic", "from": src, "to": dst,
                                   "evidence": dict(terraform_address=cdn, field=field)})
        ET.indent(root)
        return graph, ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"

    parents = {}
    for a, body in bodies.items():
        parent = reference(body.get("subnet_id")) or reference(body.get("vpc_id"))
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

    vpcs = items("vpc")
    networks = {v: [s for s in items("subnet") if parents[s] == v] for v in vpcs}
    members = {s: [a for a in bodies if parents[a] == s and kinds[a] in ICONS] for s in items("subnet")}
    outside = [a for a in bodies if kinds[a] in ICONS and parents[a] == "region"]
    columns = min(3, len(outside))
    slots = max([1] + list(map(len, members.values())))
    sw = 380 * slots
    vw = max([0] + [240 + max(1, len(ss)) * (sw + 60) for ss in networks.values()])
    rh = max(180, 40 + len(vpcs)*460 + ((len(outside)+2)//3)*190)
    ch = rh + 60
    cw = max(vw + 160, columns*320 + 80, round(ch*1.618))
    left = 190 if paths else 20
    frame("cloud", "1", "AWS Cloud", left, 20, cw, ch)
    place = REGIONS.get(region, region)
    frame("region", "cloud", "Region", left+20, 60, cw-40, rh, f": {place}" if place else "")
    if region != place:
        note("region", region, left+240, 62)
    for i, v in enumerate(vpcs):
        x, y = left+(cw-vw)//2, 140+i*460
        frame(v, "region", "VPC", x, y, vw, 340)
        note(v, bodies[v].get("cidr_block"), x+62, y+2, 116)
        for j, s in enumerate(networks[v]):
            sx = x+200+j*(sw+60)
            frame("zone:"+s, "region", "Availability Zone", sx-20, y-40, sw+40, 410)
            note("zone:"+s, bodies[s].get("availability_zone") or "chosen by AWS", sx+sw//2-90, y-21)
            public = bodies[s].get("map_public_ip_on_launch") or any(p["instance"] in members[s] for p in paths)
            frame(s, v, "Public subnet" if public else "Private subnet", sx, y+40, sw, 280)
            note(s, bodies[s].get("cidr_block"), sx+155, y+42)
            for n, a in enumerate(members[s]):
                cx, cy = sx+190+n*380, y+165
                groups = [reference(g) for g in bodies[a].get("vpc_security_group_ids", []) if reference(g) in bodies]
                for k, g in enumerate(groups):
                    key = g if g not in boxes else g+":"+a
                    frame(key, "details", "Security group", cx-165+k*10, y+70+k*20, 330-k*20, 235-k*25)
                    ports = [str(r.get("from_port")) for r in bodies[g].get("ingress", [])]
                    note(key, ", ".join(ports), cx-75, y+90+k*20, 150)
                icon(a, s, cx, cy)
        for j, a in enumerate(a for a in items("internet_gateway") if parents[a] == v):
            icon(a, v, x, y+165+j*80)
        for j, a in enumerate(a for a in items("route_table") if parents[a] == v):
            icon(a, "details", x+95, y+260-j*80)
    for i, a in enumerate(outside):
        icon(a, "region", left+cw//2+(2*(i%3)-columns+1)*160, 140+len(vpcs)*460+(i//3)*190)

    for a in items("route_table_association"):
        s, t = (reference(bodies[a].get(f)) for f in ("subnet_id", "route_table_id"))
        if s in boxes and t in boxes and not blueprint:
            graph["edges"].append({"kind": "route_association", "from": s, "to": t,
                "evidence": dict(terraform_address=a, field="subnet_id, route_table_id")})
            edge(a, s, t, detail=True)
            cells[-1].set("style", ARROW + FONT + "magiDetail=1;exitX=0;exitY=0.785714;entryX=1;entryY=0.5;")
    if paths:
        graph["nodes"].append(dict(id="internet", type="internet", parent="1"))
        graph["traffic_assumptions"] = ["Configuration inference only; no runtime probe."]
        icon("internet", "1", 60, boxes[paths[0]["gateway"]][1]+18)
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
                "direction": "request", "label": label,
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
        return (0 if cell.get("parent") in (None, "0") else 2 if cell.get("edge") else 3), 0

    cells[:] = sorted(cells, key=order)
    ET.indent(root)
    return graph, ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def diagram(doc, candidate_hash, *, blueprint=False, defaults=()):
    graph, xml = _layout(doc, candidate_hash, blueprint, defaults)
    problems = facts(doc, graph, xml)
    if problems:
        raise ValueError("Diagram differs from accepted Terraform: " + problems[0])
    return graph, xml
