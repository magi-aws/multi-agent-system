"""Resolve omitted endpoints and compile typed blueprint properties to Terraform."""
from collections import defaultdict
from copy import deepcopy
from ipaddress import IPv4Network
import json
import re

from .blueprint_contract import SERVICES, require, validate_blueprint
from .choices import options
from .terraform import PUBLIC_ACCESS_FLAGS, TERRAFORM_SETTINGS, ref, sha256

VPC, SUBNET, GROUP = "ec2.vpc", "ec2.subnet", "ec2.security_group"
TABLE, IGW, NAT = "ec2.route_table", "ec2.internet_gateway", "ec2.nat_gateway"
ROLE, PROFILE, POLICY = "iam.role", "iam.instance_profile", "iam.policy"
ENDPOINTS = {
    SUBNET: [(VPC, "vpc_id")], TABLE: [(VPC, "vpc_id")], IGW: [(VPC, "vpc_id")],
    GROUP: [(VPC, "vpc_id")], "ec2.security_group_rule": [(GROUP, "security_group_id")],
    "ec2.route_table_association": [(SUBNET, "subnet_id"), (TABLE, "route_table_id")],
    "ec2.route": [(TABLE, "route_table_id")], NAT: [(SUBNET, "subnet_id"), ("ec2.eip", "allocation_id")],
    "ec2.instance": [(SUBNET, "subnet_id"), (GROUP, "vpc_security_group_ids"), (PROFILE, "iam_instance_profile")],
    "ec2.eip": [("ec2.instance", "instance")], PROFILE: [(ROLE, "role")],
    "iam.role_policy": [(ROLE, "role")], "iam.role_policy_attachment": [(ROLE, "role"), (POLICY, "policy_arn")],
}
OPTIONAL = {"instance", "allocation_id", "policy_arn", "iam_instance_profile"}
ATTR = {"role": "name", "iam_instance_profile": "name", "policy_arn": "arn"}


WORDS = {
    VPC: ("network (VPC)", "mạng (VPC)"), SUBNET: ("subnet", "subnet"), GROUP: ("security group", "security group"),
    TABLE: ("route table", "route table"), IGW: ("internet gateway", "internet gateway"), NAT: ("NAT gateway", "NAT gateway"),
    ROLE: ("IAM role", "vai trò IAM"), PROFILE: ("instance profile", "instance profile"), POLICY: ("IAM policy", "chính sách IAM"),
    "ec2.instance": ("EC2 server", "máy EC2"), "ec2.eip": ("Elastic IP", "Elastic IP"), "ec2.route": ("route", "route"),
    "ec2.route_table_association": ("route table association", "liên kết route table"),
    "ec2.security_group_rule": ("security group rule", "quy tắc security group"),
    "iam.role_policy": ("inline policy", "chính sách nội tuyến"),
    "iam.role_policy_attachment": ("policy attachment", "liên kết chính sách"),
}


class Question(Exception):
    def __init__(self, question):
        self.question = question


def kind(t):
    if t in SERVICES:
        return SERVICES[t][0]
    return "aws_" + (t[4:] if t.startswith("ec2.") else t.replace(".", "_"))


class Plan:
    def __init__(self, blueprint, answers=(), language="en"):
        self.b = validate_blueprint(blueprint)
        self.pending = []
        self.vi = language == "vi"
        self.answers = {a["question_id"]: a["value"] for a in answers}
        self.assumptions = []
        self.defaults = {a["question_id"] for a in answers if a.get("default")}
        self.rows = {r["id"]: deepcopy(r) for r in blueprint["resources"]}
        self.groups = defaultdict(list)
        for name, r in self.rows.items():
            self.groups[r["type"]].append(name)
        self.questions = {q["path"]: q for q in blueprint["questions"]}
        self.additions = []
        self.deferred = []
        self.links = defaultdict(dict)
        self.used = defaultdict(set)
        self.document = {"terraform": TERRAFORM_SETTINGS, "resource": {}}

    def assume(self, field, value, reason):
        self.assumptions.append(dict(field=field, value=value, reason=reason))
        return value

    def ask(self, path, prompt, choices):
        if len(self.pending) >= 3:
            raise Question(self.pending[0])
        key = "bp_" + sha256(path)[:16]
        require(2 <= len(choices) <= 4, "blueprint." + path)
        if key in self.answers:
            answer = self.answers[key]
            require(any(c["value"] == answer for c in choices), "blueprint." + path)
            if key in self.defaults:
                self.assume(path, answer, "Recommended option")
            return answer
        self.pending.append(dict(id=key, topic=key, answer_schema={"type": "string"}, path=path, prompt=prompt, options=choices,
                            reason="Chọn để tiếp tục." if self.vi else "Choose one to continue."))
        raise Question(self.pending[0])

    def choose(self, path, en, vi, choices):
        cards = [dict(value=v, label=label, description=desc, **({"recommended": True} if i == 0 else {}))
                 for i, (v, label, desc) in enumerate(choices)]
        return self.ask(path, vi if self.vi else en, cards)

    def call(self, name):
        """Name a resource the way a person would: "NAT gateway", "subnet 2"."""
        row = self.rows[name]
        peers = self.groups[row["type"]]
        word = WORDS.get(row["type"], (row["type"],) * 2)[self.vi]
        own = row["properties"].get("name") or row["properties"].get("tags", {}).get("Name")
        return word + (f" {peers.index(name) + 1}" if len(peers) > 1 else "") + (f" ({own})" if own else "")

    def access_choices(self):
        # Offer one choice when the list exceeds a three-question batch.
        # A shared decision to defer unspecified rules must never grant access.
        for kinds, label in [(("ec2.security_group_rule",), "Security group"),
                             (("iam.role_policy", "iam.role_policy_attachment", POLICY), "IAM")]:
            names = [n for t in kinds for n in self.groups[t]
                     if not {"from_port", "to_port"} & self.rows[n]["properties"].keys()
                     and all(self.rows[d]["type"] in ({GROUP} if t == "ec2.security_group_rule" else {ROLE, POLICY})
                             for d in self.rows[n]["depends_on"])]
            if len(names) <= 3 or not any(r["type"] not in kinds for r in self.rows.values()):
                continue
            choice = self.choose(label.replace(" ", "_") + ".access",
                f"{label} · How should we handle {len(names)} unspecified permissions?",
                f"{label} · Xử lý {len(names)} quyền chưa rõ thế nào?",
                [("later", "Chọn sau" if self.vi else "Decide later", "Không cấp quyền" if self.vi else "Grant nothing"),
                 ("each", "Từng mục" if self.vi else "Individually", "Chọn từng quyền" if self.vi else "Review each grant")])
            if choice == "later":
                for n in names:
                    self.deferred.append(n)
                    self.assume(n, "deferred", "No permission granted / Không cấp quyền")

    def connect(self):
        # Append missing support resources to the work queue once, then resolve their own inputs.
        queue = list(self.rows)
        for name in queue:
            row = self.rows[name]
            t = row["type"]
            if t in SERVICES or name in self.deferred:
                continue
            remaining = set(row["depends_on"])
            endpoints = list(ENDPOINTS.get(t, []))
            if t == "ec2.route":
                targets = [x for x in self.rows if self.rows[x]["type"] in (IGW, NAT)]
                explicit = remaining.intersection(targets)
                if not explicit and self.groups[IGW] and self.groups[NAT]:
                    selected = self.pick(name, "gateway", targets)
                    remaining.add(selected)
                    explicit.add(selected)
                    self.assume(name + ".gateway", selected, "Use the selected gateway for this route.")
                endpoints.append((NAT, "nat_gateway_id") if explicit.intersection(self.groups[NAT])
                                 or (not explicit and not self.groups[IGW] and self.groups[NAT]) else (IGW, "gateway_id"))
            for target, field in endpoints:
                candidates = self.groups[target]
                chosen = [x for x in candidates if x in remaining]
                if t == "ec2.route_table_association" and target == SUBNET and not chosen:
                    candidates = self.unrouted(name) or candidates
                remaining.difference_update(chosen)
                if field == "instance" and chosen:
                    require("count" not in self.rows[chosen[0]]["properties"], "ec2.eip.instance.count")
                if not chosen:
                    if field == "instance" or (not candidates and field in OPTIONAL):
                        continue
                    if not candidates:
                        new = "default_" + target.replace(".", "_")
                        require(new not in self.rows, "blueprint.id")
                        self.rows[new] = dict(id=new, type=target, properties={}, depends_on=[], operation="create")
                        self.additions.append((kind(target), new))
                        candidates.append(new)
                        queue.append(new)
                        self.assume(new, target, "Required by " + name)
                    try:
                        chosen = [self.pick(name, field, candidates)]
                    except Question:
                        # Independent selections can be submitted together. Never compile a partial link.
                        if len(self.pending) == 3 or t == NAT or field == "subnet_id" and t == "ec2.route_table_association":
                            raise
                        continue
                    self.assume(name + "." + field, chosen[0], "Use the matching resource in request order."
                                if len(candidates) == len(self.groups[t]) or len(candidates) == 1
                                else "Use the selected resource.")
                require(len(chosen) == 1 or field == "vpc_security_group_ids", t + "." + field)
                self.links[name][field] = chosen
            require(not remaining, t + ".depends_on")
        if self.pending:
            raise Question(self.pending[0])

    def unrouted(self, name):
        """AWS accepts one route table per subnet, so offer only subnets no other association has."""
        taken = set()
        for other in self.groups["ec2.route_table_association"]:
            if other != name:
                taken.update(self.links[other].get("subnet_id", self.rows[other]["depends_on"]))
        return [x for x in self.groups[SUBNET] if x not in taken]

    def internet(self):
        """AWS rejects a public NAT gateway or attached Elastic IP until the VPC has an internet gateway."""
        for name in [*self.groups[NAT], *self.groups["ec2.eip"]]:
            link = self.links[name]
            if self.rows[name]["type"] == NAT and "allocation_id" in link:
                subnet = link["subnet_id"][0]
            elif "instance" in link:
                subnet = self.links[link["instance"][0]]["subnet_id"][0]
            else:
                continue
            vpc = self.links[subnet]["vpc_id"]
            gateway = next((g for g in self.groups[IGW] if self.links[g]["vpc_id"] == vpc), None)
            if gateway is None:
                gateway = "default_igw_" + vpc[0]
                require(gateway not in self.rows, "blueprint.id")
                self.rows[gateway] = dict(id=gateway, type=IGW, properties={}, depends_on=[], operation="create")
                self.groups[IGW].append(gateway)
                self.links[gateway]["vpc_id"] = vpc
                self.additions.append((kind(IGW), gateway))
                self.assume(gateway, IGW, "Required by " + name)
            self.rows[name]["properties"]["depends_on"] = [ref(f"aws_internet_gateway.{gateway}")]

    def conflicts(self):
        """Combinations that pass terraform validate and then fail on AWS."""
        resources = self.document["resource"]

        def unique(resource, path, *fields):
            seen = [json.dumps([body.get(f) for f in fields], sort_keys=True) for body in resources.get(resource, {}).values()]
            require(len(seen) == len(set(seen)), path)

        unique("aws_route", "ec2.route.destination_cidr_block", "route_table_id", "destination_cidr_block")
        unique("aws_route_table_association", "ec2.route_table_association.subnet_id", "subnet_id")
        unique("aws_internet_gateway", "ec2.internet_gateway.vpc_id", "vpc_id")
        unique("aws_security_group_rule", "ec2.security_group_rule.duplicate",
               "security_group_id", "type", "protocol", "from_port", "to_port", "cidr_blocks", "self", "source_security_group_id")
        nats = [b["allocation_id"] for b in resources.get("aws_nat_gateway", {}).values() if "allocation_id" in b]
        require(len(nats) == len(set(nats)), "ec2.nat_gateway.allocation_id")
        # Inline rules and rule resources on one group overwrite each other on every apply.
        inline = {ref(f"aws_security_group.{n}.id") for n, body in resources.get("aws_security_group", {}).items()
                  if "ingress" in body or "egress" in body}
        require(not any(b["security_group_id"] in inline for b in resources.get("aws_security_group_rule", {}).values()),
                "ec2.security_group_rule.inline")

    def pick(self, name, field, candidates):
        peers = self.groups[self.rows[name]["type"]]
        if len(candidates) == 1:
            return candidates[0]
        if self.rows[name]["type"] == "ec2.route_table_association" and field == "subnet_id":
            return candidates[0]
        if self.rows[name]["type"] == NAT and field == "subnet_id" and len(peers) > 1:
            # Offer a single placement decision for a set of per-zone gateways.
            zones = {}
            for s in candidates:
                zones.setdefault(self.rows[s]["properties"].get("availability_zone"), s)
            if None not in zones and len(zones) == len(peers):
                if self.choose("nat.placement", "Place one NAT gateway per zone?", "Đặt một NAT gateway mỗi vùng sẵn sàng?",
                               [("spread", "Mỗi vùng một NAT" if self.vi else "One per zone", ", ".join(zones)),
                                ("each", "Tự chọn" if self.vi else "Individually", "Subnet")]) == "spread":
                    return list(zones.values())[peers.index(name)]
        if len(peers) == len(candidates):
            return candidates[peers.index(name)]
        while len(candidates) > 4:
            choice = self.choose(name + "." + field + "." + str(len(candidates)), f"Which one should the {self.call(name)} use?",
                f"Chọn thành phần cho {self.call(name)}", [(x, self.call(x), self.about(x)) for x in candidates[:3]] +
                [("...", "Xem tiếp" if self.vi else "More choices", field)])
            if choice != "...":
                return choice
            candidates = candidates[3:]
        return self.choose(name + "." + field, 
                           f"Which {WORDS[self.rows[candidates[0]]['type']][0]} should the {self.call(name)} use?",
                           f"Đặt hoặc gắn {self.call(name)} vào {WORDS[self.rows[candidates[0]]['type']][1]} nào?",
                           [(x, self.call(x), self.about(x)) for x in candidates])

    def about(self, name):
        p = self.rows[name]["properties"]
        facts = [str(p[k]) for k in ("cidr_block", "availability_zone") if k in p]
        if p.get("map_public_ip_on_launch"):
            facts.append("IP công khai" if self.vi else "public IP")
        return " · ".join(facts) or ("Theo thứ tự bạn nêu" if self.vi else "In the order you listed")

    def networks(self):
        for vpc in self.groups[VPC]:
            members = [s for s in self.groups[SUBNET] if self.links[s]["vpc_id"] == [vpc]]
            used = [IPv4Network(self.rows[s]["properties"]["cidr_block"]) for s in members
                    if "cidr_block" in self.rows[s]["properties"]]
            props = self.rows[vpc]["properties"]
            if "cidr_block" not in props:
                block = used[0].supernet(new_prefix=16) if used else IPv4Network("10.0.0.0/16")
                props["cidr_block"] = self.assume(vpc + ".cidr_block", str(block), "Reserve space for subnets.")
            network = IPv4Network(props["cidr_block"])
            require(all(x.subnet_of(network) and not any(x.overlaps(y) for y in used[:i])
                        for i, x in enumerate(used)), "ec2.subnet.cidr_block")
            for s in members:
                p = self.rows[s]["properties"]
                if "cidr_block" not in p:
                    # Leave enough room for the remaining unspecified subnets.
                    prefix_size = network.prefixlen + (len(members) - 1).bit_length()
                    free = next((x for prefix in range(max(24, min(prefix_size, 28)), 29)
                                 for x in network.subnets(new_prefix=prefix)
                                 if not any(x.overlaps(y) for y in used)), None)
                    require(free, "ec2.subnet.cidr_block")
                    used.append(free)
                    p["cidr_block"] = self.assume(s + ".cidr_block", str(free), "Free range inside " + vpc)

    def put(self, resource, name, p):
        self.document["resource"].setdefault(resource, {})[name] = p

    def compile(self):
        for path, q in self.questions.items():
            if path == "/region":
                continue
            instance = self.b["resources"][int(path.split("/")[2])]["id"]
            deps = self.rows[instance]["depends_on"]
            require(not set(deps).intersection(self.groups[SUBNET]), "ec2.instance.subnet")
            by_cidr = {self.rows[n]["properties"].get("cidr_block"): n for n in self.groups[SUBNET]}
            require(all(o["value"] in by_cidr for o in q["options"]), "ec2.instance.subnet")
            try:
                answer = self.ask(path, q["question"], q["options"])
                deps.append(by_cidr[answer])
            except Question:
                if len(self.pending) == 3:
                    raise
        from .blueprint_services import Applications
        apps = Applications(self)
        if not self.pending:
            self.access_choices()
        apps.prepare()
        zones = [r["properties"]["availability_zone"] for r in self.rows.values()
                 if "availability_zone" in r["properties"]]
        region = self.b["region"]
        if not region and (not zones or "/region" in self.questions):
            cards = options("region", self.vi, {})
            if "/region" in self.questions:
                cards = self.questions["/region"]["options"]
            value = self.ask("/region", "Chọn AWS Region" if self.vi else "Choose an AWS region", cards)
            region = {"Singapore": "ap-southeast-1", "Tokyo": "ap-northeast-1", "Frankfurt": "eu-central-1"}.get(value, value)
            require(re.fullmatch(r'[a-z]{2}(-[a-z]+)+-\d', region), "blueprint.region")
        if not region:
            region = self.assume("region", zones[0][:-1], "Match the Availability Zone.")
        require(all(z[:-1] == region for z in zones), "ec2.subnet.availability_zone")
        self.document["provider"] = {"aws": {"region": region}}
        if self.pending:
            raise Question(self.pending[0])
        self.connect()
        self.internet()
        apps.network()
        self.networks()
        for name in self.groups["ec2.route_table_association"]:
            table = self.links[name]["route_table_id"][0]
            subnet = self.links[name]["subnet_id"][0]
            require(self.links[table]["vpc_id"] == self.links[subnet]["vpc_id"], "ec2.route_table_association.vpc_id")
        for name in self.groups["ec2.instance"]:
            subnet = self.links[name]["subnet_id"][0]
            props = self.rows[subnet]["properties"]
            az = self.rows[name]["properties"].get("availability_zone")
            if az and "availability_zone" not in props:
                props["availability_zone"] = self.assume(subnet + ".availability_zone", az, "Match the instance zone.")
            require(not az or props["availability_zone"] == az, "ec2.instance.availability_zone")
            for group in self.links[name]["vpc_security_group_ids"]:
                require(self.links[group]["vpc_id"] == self.links[subnet]["vpc_id"], "ec2.instance.vpc_id")
        apps.zones()
        for name, row in self.rows.items():
            if row["type"] not in SERVICES and name not in self.deferred:
                try:
                    self.resource(name, row["type"], row["properties"])
                except Question:
                    if len(self.pending) == 3 or row["type"] == "ec2.security_group_rule":
                        break
        if self.pending:
            raise Question(self.pending[0])
        apps.render()
        for name in self.groups["iam.role_policy_attachment"]:
            if name not in self.deferred and any(x in self.deferred for x in self.links[name].get("policy_arn", [])):
                del self.document["resource"]["aws_iam_role_policy_attachment"][name]
                self.deferred.append(name)
                self.assume(name, "deferred", "No attachment created because the policy was deferred.")
        require(self.document["resource"], "blueprint.empty")
        self.conflicts()
        if self.b["output_format"] == "cloudformation" and not self.cloud_document():
            selection = self.choose("/output_format", "CloudFormation is unavailable. Build Terraform?",
                                    "Chưa hỗ trợ CloudFormation cho gói này. Tạo Terraform?",
                                    [("terraform", "Terraform", "main.tf"), ("stop", "Dừng" if self.vi else "Stop", "CloudFormation")])
            require(selection == "terraform", "blueprint.cloudformation")
        return self.document

    def cloud_document(self):
        # The catalog projector expects a single bucket named app and one isolated routing domain.
        resources = deepcopy(self.document["resource"])
        if not resources or any("tags" in body or "availability_zone" in body or "key_name" in body or "count" in body
                                for group in resources.values() for body in group.values()):
            return None
        allowed = {"aws_s3_bucket", "aws_s3_bucket_public_access_block", "aws_s3_bucket_versioning",
                   "aws_s3_bucket_server_side_encryption_configuration", "aws_vpc", "aws_subnet", "aws_route_table",
                   "aws_route_table_association", "aws_instance", "aws_security_group"}
        if resources.keys() - allowed:
            return None
        if "aws_vpc" in resources:
            subnets = resources.get("aws_subnet", {})
            associations = resources.get("aws_route_table_association", {})
            if len(resources.get("aws_route_table", {})) != 1 or len(associations) != len(subnets) or {
                    a["subnet_id"] for a in associations.values()} != {ref(f"aws_subnet.{n}.id") for n in subnets}:
                return None
            for subnet in subnets.values():
                subnet["assign_ipv6_address_on_creation"] = False
        for t, group in resources.items():
            if t not in ("aws_subnet", "aws_route_table_association"):
                if len(group) != 1:
                    return None
                resources[t] = {"app": next(iter(group.values()))}
        if "aws_security_group" in resources:
            sg = resources["aws_security_group"]["app"]
            if "aws_instance" not in resources or "name" in sg:
                return None
            sg.setdefault("description", "EC2")
            sg.setdefault("ingress", [])
            sg.setdefault("egress", [])
            if "data" in self.document:
                resources["aws_instance"]["app"]["ami"] = ref("var.ami_id")
        if resources.get("aws_s3_bucket_versioning", {}).get("app", {}).get("versioning_configuration", {}).get("status") == "Disabled":
            return None
        return self.document | {"resource": resources}

    def resource(self, name, t, p):
        def default(key, value, reason):
            if key not in p:
                p[key] = self.assume(name + "." + key, value, reason)

        for field, targets in self.links[name].items():
            refs = [ref(f'{kind(self.rows[x]["type"])}.{x}.{ATTR.get(field, "id")}') for x in targets]
            p[field] = refs if field == "vpc_security_group_ids" else refs[0]
        if t == VPC:
            default("enable_dns_support", True, "Resolve internal AWS names.")
        elif t == SUBNET:
            default("map_public_ip_on_launch", False, "Keep new instances private.")
        elif t == "ec2.route":
            default("destination_cidr_block", "0.0.0.0/0", "Route non-local IPv4 traffic to the selected gateway.")
        elif t == GROUP:
            if "egress" not in p and not any(x not in self.deferred and self.links[x]["security_group_id"] == [name] and
                                             self.rows[x]["properties"].get("type", "egress") == "egress"
                                             for x in self.groups["ec2.security_group_rule"]):
                self.assume(name + ".egress", [], "No outbound rule was requested, so outbound traffic stays blocked.")
            for direction in ("ingress", "egress"):
                for rule in p.get(direction, []):
                    rule.update(description="", ipv6_cidr_blocks=[], prefix_list_ids=[], security_groups=[], self=False)
        elif t == "ec2.security_group_rule":
            if "from_port" not in p and "to_port" not in p:
                group = self.links[name]["security_group_id"][0]
                cards = [("443", "HTTPS (443)", "Cho phép gọi ra HTTPS" if self.vi else "Allow outbound HTTPS"),
                         ("80", "HTTP (80)", "Cho phép gọi ra HTTP" if self.vi else "Allow outbound HTTP")]
                choice = self.choose(name + ".port", f"What should the {self.call(name)} allow?", f"{self.call(name)} cho phép gì?",
                    [c for c in cards if c[0] not in self.used[group]] +
                    [("later", "Chọn sau" if self.vi else "Decide later", "Không tạo quy tắc" if self.vi else "No rule is created"),
                     *([("stop", "Dừng" if self.vi else "Stop", "Security group")] if len(self.used[group]) == 2 else [])])
                require(choice != "stop", "ec2.security_group_rule")
                if choice == "later":
                    self.deferred.append(name)
                    self.assume(name, "deferred", "No rule created until its port is known.")
                    return
                self.used[group].add(choice)
                p["from_port"] = p["to_port"] = int(choice)
            default("type", "egress", "Avoid inbound access.")
            default("protocol", "tcp", "Use TCP for HTTPS.")
            default("from_port", p.get("to_port", 443), "Limit traffic to a single port.")
            default("to_port", p["from_port"], "Limit traffic to a single port.")
            if "cidr_blocks" not in p:
                default("self", True, "Restrict traffic to this group.")
        elif t == NAT:
            default("connectivity_type", "public" if "allocation_id" in p else "private", "Only an allocated EIP enables public NAT.")
        elif t == "ec2.instance":
            default("instance_type", "t3.micro", "Start with a small instance.")
            default("associate_public_ip_address", False, "No public address by default.")
            default("metadata_options", {"http_tokens": "required"}, "Require IMDSv2.")
            default("root_block_device", {"encrypted": True}, "Protect the root disk.")
            if "image_id" in p:
                p["ami"] = p.pop("image_id")
            else:
                path = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
                self.document.setdefault("data", {})["aws_ssm_parameter"] = {"al2023": {"name": path}}
                default("ami", ref("data.aws_ssm_parameter.al2023.value"), "Use the regional Amazon Linux 2023 image.")
        elif t == "s3.bucket":
            if "name" in p:
                p["bucket"] = p.pop("name")
            else:
                default("bucket_prefix", "magi-", "Let AWS provider generate a unique name.")
            address = {"bucket": ref(f"aws_s3_bucket.{name}.id")}
            flags = p.pop("public_access_block", {})
            for flag in PUBLIC_ACCESS_FLAGS:
                if flag not in flags:
                    flags[flag] = self.assume(name + "." + flag, True, "Block public access.")
            self.put("aws_s3_bucket_public_access_block", name, address | flags)
            sse = p.pop("server_side_encryption_configuration", None)
            encryption = (sse["rule"][0]["apply_server_side_encryption_by_default"][0] if sse else
                          self.assume(name + ".encryption", {"sse_algorithm": "AES256"}, "Encrypt objects with SSE-S3."))
            self.put("aws_s3_bucket_server_side_encryption_configuration", name,
                     address | {"rule": {"apply_server_side_encryption_by_default": encryption}})
            if "versioning" in p:
                self.put("aws_s3_bucket_versioning", name, address | {
                    "versioning_configuration": p.pop("versioning")["versioning_configuration"][0]})
        elif t == "dynamodb.table":
            default("name", name if len(name) >= 3 else "table_" + name, "Use the table identifier.")
            default("billing_mode", "PAY_PER_REQUEST", "Scale with usage.")
            if p["billing_mode"] == "PROVISIONED":
                for field in ("read_capacity", "write_capacity"):
                    default(field, 1, "Start at minimum capacity.")
            default("hash_key", "id" if p.get("range_key") != "id" else "pk", "Provide a partition key.")
            require(p["hash_key"] != p.get("range_key"), "dynamodb.table.range_key")
            default("attribute", [dict(name=p[k], type="S") for k in ("hash_key", "range_key") if k in p],
                    "Use string keys.")
            if "ttl" in p:
                for k, v in (("enabled", False), ("attribute_name", "ttl")):
                    if k not in p["ttl"][0]:
                        p["ttl"][0][k] = self.assume(name + ".ttl." + k, v, "Avoid unintended expiry.")
        elif t == ROLE:
            if any(self.links[x]["role"] == [name] for x in self.groups[PROFILE]):
                service = self.assume(name + ".principal", "ec2", "Instance profiles use EC2 trust.")
            else:
                service = self.choose(name + ".principal", f"Which service will use the {self.call(name)}?", f"Dịch vụ nào sẽ dùng {self.call(name)}?",
                                      [("ec2", "EC2", "ec2.amazonaws.com"), ("lambda", "Lambda", "lambda.amazonaws.com")])
            p["assume_role_policy"] = json.dumps(dict(Version="2012-10-17", Statement=[dict(
                Effect="Allow", Action="sts:AssumeRole", Principal={"Service": service + ".amazonaws.com"})]))
        elif t in (POLICY, "iam.role_policy", "iam.role_policy_attachment") and "policy_arn" not in p:
            choice = self.choose(name + ".permissions", f"Which access should the {self.call(name)} grant?", f"Quyền nào cho {self.call(name)}?",
                [("later", "Chọn sau" if self.vi else "Decide later", "Không gắn quyền" if self.vi else "No attachment"),
                 ("AmazonS3ReadOnlyAccess", "S3", "Chỉ đọc S3" if self.vi else "Read S3 only"),
                 ("AmazonDynamoDBReadOnlyAccess", "DynamoDB", "Chỉ đọc DynamoDB" if self.vi else "Read DynamoDB only")])
            if choice == "later":
                self.deferred.append(name)
                self.assume(name, "deferred", "No policy or attachment created.")
                return
            arn = "arn:aws:iam::aws:policy/" + choice
            if t == "iam.role_policy_attachment":
                p["policy_arn"] = arn
            else:
                self.document.setdefault("data", {}).setdefault("aws_iam_policy", {})[name] = {"arn": arn}
                p["policy"] = ref(f"data.aws_iam_policy.{name}.policy")
        self.put(kind(t), name, p)
