"""Support resources and traffic for a single application in one VPC."""
from ipaddress import IPv4Network
import json
import re

from .blueprint_contract import SERVICES, require
from .blueprint_render import GROUP, IGW, NAT, SUBNET, TABLE, VPC, Question, kind
from .hcl import Template
from .terraform import ref

LB, TG, LISTENER = "elbv2.load_balancer", "elbv2.target_group", "elbv2.listener"
DB, SUBNETS = "rds.instance", "rds.subnet_group"
SERVICE, TASK, CLUSTER = "ecs.service", "ecs.task_definition", "ecs.cluster"
LOG, QUEUE, VM = "logs.group", "sqs.queue", "ec2.instance"
ASSOC, ROUTE = "ec2.route_table_association", "ec2.route"
ALLOWED = {
    LB: (SUBNET, VPC, GROUP), TG: (VPC, VM), LISTENER: (LB, TG),
    DB: (SUBNETS, GROUP, VM, SERVICE), SUBNETS: (SUBNET,),
    SERVICE: (CLUSTER, TASK, SUBNET, GROUP, TG, LISTENER, QUEUE), TASK: (LOG,),
}


def link(t, name, attr="id"):
    return ref(f"{kind(t)}.{name}.{attr}")


class Applications:
    def __init__(self, plan):
        self.plan = plan
        self.rows, self.groups, self.links = plan.rows, plan.groups, plan.links
        self.resources = plan.document["resource"]
        self.routes = {}
        self.tables = {}
        self.active = any(self.groups[t] for t in SERVICES)

    def props(self, name):
        return self.rows[name]["properties"]

    def deps(self, name, t):
        return [n for n in self.rows[name]["depends_on"] if self.rows[n]["type"] == t]

    def add(self, t, name, **links):
        require(name not in self.rows, "blueprint." + name)
        self.rows[name] = dict(type=t, properties={}, depends_on=[], id=name, operation="create")
        self.groups[t].append(name)
        self.links[name].update({key: [value] for key, value in links.items()})
        self.plan.additions.append((kind(t), name))
        self.plan.assume(name, t, "Required support / Thành phần cần thiết")
        return name

    def one(self, t):
        names = self.groups[t]
        require(len(names) <= 1, t + ".ambiguous")
        return names[0] if names else self.add(t, "default_" + t.replace(".", "_"))

    def default(self, name, key, value, reason="Application default / Mặc định ứng dụng"):
        p = self.props(name)
        if key not in p:
            p[key] = self.plan.assume(name + "." + key, value, reason)
        return p[key]

    def prepare(self):
        if not self.active:
            return
        g = self.groups
        for row in self.rows.values():
            t = row["type"]
            if t in SERVICES:
                require(all(self.rows[d]["type"] in ALLOWED.get(t, ()) for d in row["depends_on"]), t + ".depends_on")
        if g[LISTENER] or (g[LB] and (g[VM] or g[SERVICE] or g[TG])) or (g[SERVICE] and g[TG]):
            self.listener = self.one(LISTENER)
            self.one(LB)
            self.one(TG)
        if g[SERVICE]:
            self.service = self.one(SERVICE)
            require(self.props(self.service).get("launch_type", "FARGATE") == "FARGATE", SERVICE + ".launch_type")
            self.cluster = self.one(CLUSTER)
            self.one(TASK)
        if g[TASK]:
            self.task = self.one(TASK)
            self.log = self.one(LOG)
        if g[DB]:
            self.db = self.one(DB)
            self.one(SUBNETS)
        if g[LB] or g[TG] or g[SUBNETS] or g[SERVICE]:
            self.vpc = self.one(VPC)
        if g[LB]:
            self.lb = self.one(LB)
            if "internal" not in self.props(self.lb):
                try:
                    choice = self.plan.choose(self.lb + ".internal", "Who can reach the load balancer?",
                        "Ai được truy cập load balancer?", [
                            ("internal", "Internal", "VPC"), ("public", "Public", "Internet"),
                            ("later", "Chọn sau" if self.plan.vi else "Decide later", "Internal")])
                    self.default(self.lb, "internal", choice != "public")
                except Question:
                    pass
        if g[SERVICE] and not g[NAT]:
            try:
                choice = self.plan.choose(self.service + ".network", "How should tasks pull images?",
                    "Task tải image qua đâu?", [
                        ("nat", "Private subnet", "NAT gateway · tính phí" if self.plan.vi else "NAT gateway · hourly cost"),
                        ("public", "Public IPv4", "Internet gateway"),
                        ("later", "Chọn sau" if self.plan.vi else "Decide later", "Không tạo service" if self.plan.vi else "Omit service")])
                if choice == "later":
                    self.plan.deferred.append(self.service)
                self.public_task = choice == "public"
            except Question:
                pass
        else:
            self.public_task = False
        if self.plan.pending:
            return
        if g[LB] and len(g[VM]) > 1 and not g[SUBNET]:
            subnets = [self.add(SUBNET, "app_zone_" + str(i), vpc_id=self.vpc) for i in range(2)]
            for i, vm in enumerate(g[VM]):
                self.rows[vm]["depends_on"].append(subnets[i % 2])
        if g[TG]:
            self.tg = self.one(TG)
            self.targets = self.deps(self.tg, VM) or ([] if g[SERVICE] else g[VM])
            require(not (g[SERVICE] and self.targets), TG + ".target_type")
            require(not (g[SERVICE] and g[VM] and not self.deps(self.service, TG)), TG + ".ambiguous")

    def routed(self, subnet, gateway):
        if subnet in self.routes:
            require(self.routes[subnet] == gateway, subnet + ".route")
            return
        require(not any(self.links[a]["subnet_id"] == [subnet] for a in self.groups[ASSOC]), subnet + ".route")
        if gateway not in self.tables:
            table = self.add(TABLE, "route_to_" + gateway, vpc_id=self.vpc)
            self.tables[gateway] = table
            field = "gateway_id" if gateway in self.groups[IGW] else "nat_gateway_id"
            self.add(ROUTE, "default_to_" + gateway, route_table_id=table, **{field: gateway})
        self.add(ASSOC, "associate_" + subnet, subnet_id=subnet, route_table_id=self.tables[gateway])
        self.routes[subnet] = gateway

    def subnets(self, owner, public=False, minimum=2):
        names = self.deps(owner, SUBNET)
        if not names:
            names = [s for s in self.groups[SUBNET] if (self.routes.get(s) in self.groups[IGW]) == public
                     and (self.rows[owner]["type"] != SERVICE or self.routes.get(s) in self.groups[NAT] or public)]
            names = names[:minimum]
        while len(names) < minimum:
            names.append(self.add(SUBNET, f"{owner}_subnet_{len(names)}", vpc_id=self.vpc))
        for s in names:
            if public:
                self.routed(s, self.one_gateway())
            else:
                require(self.routes.get(s) not in self.groups[IGW], owner + ".private_subnet")
        return names

    def one_gateway(self):
        if not self.groups[IGW]:
            return self.add(IGW, "app_igw", vpc_id=self.vpc)
        return self.one(IGW)

    def security(self, owner):
        groups = self.deps(owner, GROUP)
        require(len(groups) <= 1, owner + ".security_group")
        return groups[0] if groups else self.add(GROUP, owner + "_sg", vpc_id=self.vpc)

    def network(self):
        g = self.groups
        for a in g[ASSOC]:
            subnet = self.links[a]["subnet_id"][0]
            for r in g[ROUTE]:
                route = self.links[r]
                if (route["route_table_id"] == self.links[a]["route_table_id"] and
                        self.props(r).get("destination_cidr_block", "0.0.0.0/0") == "0.0.0.0/0"):
                    self.routes[subnet] = (route.get("gateway_id") or route["nat_gateway_id"])[0]
        pairs = []
        if len(g[VPC]) == 1:
            self.vpc = g[VPC][0]
            for nat in g[NAT]:
                s = self.links[nat]["subnet_id"][0]
                if "allocation_id" not in self.links[nat] or s in self.routes:
                    continue
                table = next((self.links[a]["route_table_id"][0] for a in g[ASSOC] if self.links[a]["subnet_id"] == [s]), None)
                if table:
                    igw = self.one_gateway()
                    self.add(ROUTE, "internet_" + table, route_table_id=table, gateway_id=igw)
                    for a in g[ASSOC]:
                        if self.links[a]["route_table_id"] == [table]:
                            self.routes[self.links[a]["subnet_id"][0]] = igw
                else:
                    self.routed(s, self.one_gateway())
        if g[LB]:
            self.front = self.security(self.lb)
            require(all(self.front not in self.links[n]["vpc_security_group_ids"] for n in g[VM]), LB + ".security_group")
            self.edge = self.subnets(self.lb, not self.props(self.lb)["internal"])
            pairs.append(self.edge)
        for vm in g[VM]:
            p = self.props(vm)
            if "scaling" not in p:
                continue
            require(g[VM] == [vm] and g[LB] and g[LISTENER] and self.targets == [vm] and
                    not self.props(self.lb)["internal"] and
                    not any(vm in self.rows[n]["depends_on"] for n in g["ec2.eip"]), VM + ".scaling")
            self.private = [s for s in g[SUBNET] if self.routes.get(s) not in g[IGW]]
            require(len(self.private) == len(self.edge) == 2 and self.private[0] == self.links[vm]["subnet_id"][0]
                    and all(not self.props(s).get("map_public_ip_on_launch") for s in self.private), VM + ".scaling")
            pairs.append(self.private)
        if g[SUBNETS]:
            self.dbgroup = self.one(SUBNETS)
            public = bool(g[DB] and self.props(self.db).get("publicly_accessible"))
            self.storage = self.subnets(self.dbgroup, public)
            pairs.append(self.storage)
            if g[DB]:
                self.back = self.add(GROUP, self.db + "_sg", vpc_id=self.vpc)
                if public:
                    for key in ("enable_dns_support", "enable_dns_hostnames"):
                        require(self.default(self.vpc, key, True), DB + "." + key)
                if az := self.props(self.db).get("availability_zone"):
                    if not any(self.props(s).get("availability_zone") == az for s in self.storage):
                        require(self.default(self.storage[0], "availability_zone", az) == az, DB + ".availability_zone")
        if g[SERVICE] and self.service not in self.plan.deferred:
            self.app = self.security(self.service)
            require(self.app != getattr(self, "front", None), SERVICE + ".security_group")
            self.tasks = self.subnets(self.service, self.public_task, 1)
            require(self.props(self.vpc).get("enable_dns_support", True), SERVICE + ".dns")
            if not self.public_task:
                if not g[NAT]:
                    igw = self.one_gateway()
                    subnet = next((s for s in self.routes if self.routes[s] == igw), None)
                    if not subnet:
                        subnet = self.add(SUBNET, "nat_public", vpc_id=self.vpc)
                        self.routed(subnet, igw)
                    ip = self.add("ec2.eip", "nat_address")
                    nat = self.add(NAT, "app_nat", allocation_id=ip, subnet_id=subnet)
                    self.props(nat)["depends_on"] = [ref("aws_internet_gateway." + igw)]
                for s in self.tasks:
                    nat = self.routes.get(s) or self.one(NAT)
                    require(nat in g[NAT] and "allocation_id" in self.links[nat], SERVICE + ".nat_gateway")
                    self.routed(self.links[nat]["subnet_id"][0], self.one_gateway())
                    self.routed(s, nat)
        if not pairs and g[NAT] and not self.active and len(g[VPC]) == 1:
            public = [s for s in g[SUBNET] if self.routes.get(s) in g[IGW]]
            private = [s for s in g[SUBNET] if self.routes.get(s) in g[NAT]]
            if len(public) == len(private) and len(public) * 2 == len(g[SUBNET]):
                pairs.extend([public, private])
        self.pairs = pairs

    def zones(self):
        g = self.groups
        if not self.pairs and not g[NAT]:
            return
        explicit = sorted({self.props(s)["availability_zone"] for s in g[SUBNET] if "availability_zone" in self.props(s)})
        if g[LB]:
            require(all(IPv4Network(self.props(s)["cidr_block"]).prefixlen <= 27 for s in self.edge), LB + ".cidr_block")
            for s, zone in zip((s for s in self.edge if "availability_zone" not in self.props(s)),
                               (z for z in explicit if not any(self.props(s).get("availability_zone") == z for s in self.edge))):
                self.default(s, "availability_zone", zone)
        for group in self.pairs + [g[SUBNET]]:
            taken = [self.props(s)["availability_zone"] for s in group if "availability_zone" in self.props(s)]
            if group in self.pairs:
                require(len(set(taken)) == len(taken), "ec2.subnet.availability_zone")
            for i, s in enumerate(group):
                if "availability_zone" in self.props(s):
                    continue
                if group not in self.pairs and g[LB]:
                    self.default(s, "availability_zone", self.props(self.edge[i % len(self.edge)])["availability_zone"])
                    continue
                data = dict(state="available")
                if explicit:
                    data["exclude_names"] = explicit
                self.plan.document.setdefault("data", {})["aws_availability_zones"] = {"available": data}
                index = i % 2 if group not in self.pairs else 0
                while True:
                    value = Template('${data.aws_availability_zones.available.names[%d]}' % index)
                    if group not in self.pairs or value not in taken:
                        break
                    index += 1
                taken.append(self.default(s, "availability_zone", value))

    def extra(self, resource, name, /, **body):
        require(name not in self.resources.get(resource, {}), resource + "." + name)
        self.plan.additions.append((resource, name))
        self.plan.put(resource, name, body)

    def rule(self, group, direction, port, peer=None, cidr=None):
        body = dict(type=direction, protocol="tcp", from_port=port, to_port=port, security_group_id=link(GROUP, group))
        if peer:
            body["source_security_group_id"] = link(GROUP, peer)
        else:
            body["cidr_blocks"] = [cidr]
        rules = self.resources.get("aws_security_group_rule", {})
        if any(all(r.get(k) == v for k, v in body.items()) for r in rules.values()):
            return
        self.extra("aws_security_group_rule", f"app_{direction}_{len(rules)}", **body)
        self.plan.assume(group + "." + direction + "." + str(port), peer or cidr, "TCP")
        self.plan.assumptions[:] = [a for a in self.plan.assumptions if a["field"] != group + "." + direction]

    def allow(self, source, target, port):
        require(source != target, "ec2.security_group.shared")
        self.rule(source, "egress", port, target)
        self.rule(target, "ingress", port, source)

    def render(self):
        g = self.groups
        for vm in g[VM]:
            subnet = self.links[vm]["subnet_id"][0]
            if self.routes.get(subnet) in g[NAT]:
                self.rule(self.links[vm]["vpc_security_group_ids"][0], "egress", 443, cidr="0.0.0.0/0")
        if not self.active:
            return
        if g[TG] or g[LB]:
            self.balance()
        if g[TASK]:
            self.compute()
        if g[SUBNETS]:
            self.database()
        for name in g[CLUSTER]:
            self.default(name, "name", name)
        for name in g[LOG]:
            self.default(name, "name", "/ecs/" + name)
            require(self.default(name, "retention_in_days", 14) in (1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365),
                    LOG + ".retention_in_days")
        for name in g[QUEUE]:
            p = self.props(name)
            fifo = p.get("fifo_queue", False)
            queue = self.default(name, "name", name + (".fifo" if fifo else ""))
            require(queue.endswith(".fifo") == fifo and re.fullmatch(r"[\w-]+(\.fifo)?", queue) and len(queue) <= 80,
                    QUEUE + ".name")
        for name in g["cloudwatch.alarm"]:
            self.default(name, "alarm_name", name)
            for key, value in dict(namespace="AWS/EC2", metric_name="CPUUtilization", statistic="Average",
                                   period=300, evaluation_periods=2, threshold=80,
                                   comparison_operator="GreaterThanThreshold").items():
                self.default(name, key, value)
        if hasattr(self, "app"):
            deps = self.props(self.service)["depends_on"]
            deps.extend(ref("aws_security_group_rule." + n) for n, r in self.resources["aws_security_group_rule"].items()
                        if r["security_group_id"] == link(GROUP, self.app))
        for t in SERVICES:
            for name in g[t]:
                if name not in self.plan.deferred:
                    self.plan.put(kind(t), name, self.props(name))

    def storage_access(self, vm):
        buckets, queues = self.deps(vm, "s3.bucket"), self.deps(vm, QUEUE)
        if not buckets and not queues:
            return
        require(len(buckets) <= 1 and len(queues) <= 1 and self.links[vm].get("iam_instance_profile"), VM + ".access")
        profile = self.links[vm]["iam_instance_profile"][0]
        role = self.links[profile]["role"][0]
        group = self.links[vm]["vpc_security_group_ids"][0]
        region = self.plan.document["provider"]["aws"]["region"]
        statements = []
        if buckets:
            statements.append(dict(Effect="Allow", Resource=link("s3.bucket", buckets[0], "arn") + "/*",
                                   Action=["s3:GetObject", "s3:PutObject"]))
            tables = {self.links[a]["route_table_id"][0] for a in self.groups[ASSOC]
                      if self.links[a]["subnet_id"][0] in self.private}
            require(tables, VM + ".s3")
            self.extra("aws_vpc_endpoint", "uploads", vpc_id=link(VPC, self.vpc), service_name=f"com.amazonaws.{region}.s3",
                       vpc_endpoint_type="Gateway", route_table_ids=[link(TABLE, n) for n in sorted(tables)])
            self.rule(group, "egress", 443, cidr="0.0.0.0/0")
        if queues:
            statements.append(dict(Effect="Allow", Resource=link(QUEUE, queues[0], "arn"),
                                   Action=["sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]))
            if not self.groups[NAT]:
                require(self.props(self.vpc).get("enable_dns_hostnames") and self.props(self.vpc)["enable_dns_support"], VM + ".dns")
                self.extra("aws_security_group", "queue_endpoint", vpc_id=link(VPC, self.vpc))
                self.allow(group, "queue_endpoint", 443)
                self.extra("aws_vpc_endpoint", "jobs", vpc_id=link(VPC, self.vpc), service_name=f"com.amazonaws.{region}.sqs",
                           vpc_endpoint_type="Interface", private_dns_enabled=True, security_group_ids=[link(GROUP, "queue_endpoint")],
                           subnet_ids=[link(SUBNET, s) for s in self.private])
        self.extra("aws_iam_role_policy", vm, role=link("iam.role", role, "name"),
                   policy=Template(json.dumps(dict(Version="2012-10-17", Statement=statements))))

    def scaling(self, vm):
        self.storage_access(vm)
        p = self.props(vm)
        sizes = p["scaling"]
        low = sizes["min_size"]
        template = dict(image_id=p["ami"], instance_type=p["instance_type"], metadata_options=p["metadata_options"],
                        network_interfaces=dict(associate_public_ip_address=False, security_groups=p["vpc_security_group_ids"]),
                        block_device_mappings=dict(device_name="/dev/xvda", ebs=dict(volume_type="gp3", **p["root_block_device"])))
        if "iam_instance_profile" in p:
            template["iam_instance_profile"] = dict(name=p["iam_instance_profile"])
        self.extra("aws_launch_template", vm, **template)
        # ELB checks would keep replacing servers until the app is installed.
        self.extra("aws_autoscaling_group", vm, **sizes, desired_capacity=low,
                   vpc_zone_identifier=[link(SUBNET, s) for s in self.private],
                   target_group_arns=[link(TG, self.tg, "arn")], health_check_type="EC2", health_check_grace_period=300,
                   depends_on=[ref("aws_lb_listener." + self.listener)],
                   launch_template=dict(id=ref(f"aws_launch_template.{vm}.id"), version=ref(f"aws_launch_template.{vm}.latest_version")),
                   instance_refresh=dict(strategy="Rolling", preferences=dict(min_healthy_percentage=0 if low == 1 else 50)))
        if sizes["max_size"] > low:
            self.extra("aws_autoscaling_policy", vm, name="average-cpu", policy_type="TargetTrackingScaling",
                       autoscaling_group_name=ref(f"aws_autoscaling_group.{vm}.name"),
                       target_tracking_configuration=dict(target_value=50, predefined_metric_specification=dict(
                           predefined_metric_type="ASGAverageCPUUtilization")))

    def balance(self):
        g = self.groups
        network = False
        if g[LB]:
            lb = self.props(self.lb)
            mode = self.default(self.lb, "load_balancer_type", "application")
            require(mode in ("application", "network"), LB + ".load_balancer_type")
            network = mode == "network"
            if not lb["internal"]:
                lb["depends_on"] = [ref(kind(t) + "." + n) for t in (ASSOC, ROUTE) for n in g[t]]
            lb.update(subnets=[link(SUBNET, s) for s in self.edge], security_groups=[link(GROUP, self.front)])
        if not g[TG]:
            return
        tg = self.props(self.tg)
        protocol = self.default(self.tg, "protocol", "TCP" if network else "HTTP")
        require(protocol in (("TCP",) if network else ("HTTP", "HTTPS")), TG + ".protocol")
        port = self.default(self.tg, "port", 443 if protocol == "HTTPS" else 80)
        tg.update(vpc_id=link(VPC, self.vpc), target_type="ip" if g[SERVICE] else "instance")
        health = tg.pop("health_check", [{}])[0]
        require(not health or health["path"].startswith("/"), TG + ".health_check")
        tg["health_check"] = dict(protocol="HTTP" if health and network else protocol, **health)
        if not network:
            tg["health_check"].setdefault("path", "/")
        for vm in self.targets:
            if "scaling" in self.props(vm):
                require(not network, LB + ".scaling")
                self.scaling(vm)
                continue
            body = dict(target_group_arn=link(TG, self.tg, "arn"), port=port, target_id=link(VM, vm))
            if "count" in self.props(vm):
                body.update(count=self.props(vm)["count"], target_id=Template("${aws_instance." + vm + "[count.index].id}"))
            self.extra("aws_lb_target_group_attachment", vm, **body)
        if not g[LISTENER]:
            return
        p = self.props(self.listener)
        protocol = self.default(self.listener, "protocol", "TCP" if network else "HTTP")
        require(protocol in (("TCP", "TLS") if network else ("HTTP", "HTTPS")), LISTENER + ".protocol")
        if protocol in ("HTTPS", "TLS") and not p.get("certificate_arn"):
            require(protocol == "HTTPS", LISTENER + ".certificate_arn")
            p["protocol"] = self.plan.assume(self.listener + ".protocol", "HTTP",
                "No certificate, HTTP only / Thiếu certificate, chỉ dùng HTTP")
        if "certificate_arn" in p:
            region = self.plan.document["provider"]["aws"]["region"]
            require(protocol in ("TLS", "HTTPS") and re.fullmatch(
                rf"arn:aws:acm:{region}:\d{{12}}:certificate/[a-f0-9-]{{36}}", p["certificate_arn"]), LISTENER + ".certificate_arn")
        incoming = self.default(self.listener, "port", 443 if p["protocol"] in ("HTTPS", "TLS") else 80)
        p.update(load_balancer_arn=link(LB, self.lb, "arn"),
                 default_action=dict(type="forward", target_group_arn=link(TG, self.tg, "arn")))
        self.rule(self.front, "ingress", incoming, cidr=self.props(self.vpc)["cidr_block"] if lb["internal"] else "0.0.0.0/0")
        for vm in self.targets:
            self.allow(self.front, self.links[vm]["vpc_security_group_ids"][0], port)

    def database(self):
        self.default(self.dbgroup, "name", self.dbgroup)
        self.props(self.dbgroup)["subnet_ids"] = [link(SUBNET, s) for s in self.storage]
        if not self.groups[DB]:
            return
        db = self.props(self.db)
        engine = self.default(self.db, "engine", "postgres")
        require(engine in ("mysql", "postgres", "mariadb"), DB + ".engine")
        port = self.default(self.db, "port", 5432 if engine == "postgres" else 3306)
        identifier = self.default(self.db, "name", self.db.replace("_", "-"))
        require(re.fullmatch("[a-z][a-z0-9-]{0,62}", identifier) and "--" not in identifier and not identifier.endswith("-"), DB + ".name")
        db["identifier"] = db.pop("name")
        self.default(self.db, "instance_type", "db.t3.micro")
        db["instance_class"] = db.pop("instance_type")
        require(not db["instance_class"].startswith("db.t2."), DB + ".instance_type")
        require(self.default(self.db, "storage_type", "gp3") in ("gp2", "gp3"), DB + ".storage_type")
        require(self.default(self.db, "allocated_storage", 20) >= 20, DB + ".allocated_storage")
        require(self.default(self.db, "storage_encrypted", True), DB + ".storage_encrypted")
        self.default(self.db, "publicly_accessible", False)
        self.default(self.db, "deletion_protection", True)
        db.update(username="dbadmin", manage_master_user_password=True, backup_retention_period=7,
                  skip_final_snapshot=False, final_snapshot_identifier=identifier[:56] + "-final",
                  db_subnet_group_name=link(SUBNETS, self.dbgroup, "name"), vpc_security_group_ids=[link(GROUP, self.back)])
        clients = self.deps(self.db, GROUP)
        if not clients:
            clients = [self.links[v]["vpc_security_group_ids"][0] for v in self.deps(self.db, VM) or self.groups[VM]]
            if hasattr(self, "app"):
                clients.append(self.app)
        for client in dict.fromkeys(clients):
            self.allow(client, self.back, port)

    def compute(self):
        task = self.props(self.task)
        self.default(self.task, "family", self.task)
        role = "execution_" + self.task
        trust = dict(Version="2012-10-17", Statement=[dict(Effect="Allow", Action="sts:AssumeRole",
                                                           Principal={"Service": "ecs-tasks.amazonaws.com"})])
        self.extra("aws_iam_role", role, assume_role_policy=json.dumps(trust))
        self.extra("aws_iam_role_policy_attachment", role, role=ref(f"aws_iam_role.{role}.name"),
                   policy_arn="arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy")
        port = self.props(self.tg)["port"] if self.groups[TG] else 80
        image = self.plan.assume(self.task + ".image", "public.ecr.aws/docker/library/nginx:stable",
                                 "Replace this placeholder image / Phải thay image mẫu này")
        container = dict(name="app", image=image, essential=True, portMappings=[dict(containerPort=port)],
                         logConfiguration=dict(logDriver="awslogs", options={
                             "awslogs-group": link(LOG, self.log, "name"), "awslogs-stream-prefix": "ecs",
                             "awslogs-region": self.plan.document["provider"]["aws"]["region"]}))
        task.update(cpu="256", memory="512", network_mode="awsvpc", requires_compatibilities=["FARGATE"],
                    execution_role_arn=ref(f"aws_iam_role.{role}.arn"),
                    depends_on=[ref("aws_iam_role_policy_attachment." + role)])
        if hasattr(self, "app"):
            service = self.props(self.service)
            self.default(self.service, "name", self.service)
            self.default(self.service, "desired_count", 1)
            deps = [ref(kind(t) + "." + n) for t in (ASSOC, ROUTE) for n in self.groups[t]]
            service.update(cluster=link(CLUSTER, self.cluster, "arn"), task_definition=link(TASK, self.task, "arn"),
                           launch_type="FARGATE", depends_on=deps,
                           network_configuration=dict(subnets=[link(SUBNET, s) for s in self.tasks],
                               security_groups=[link(GROUP, self.app)], assign_public_ip=self.public_task))
            self.rule(self.app, "egress", 443, cidr="0.0.0.0/0")
            if self.groups[TG]:
                service["load_balancer"] = dict(target_group_arn=link(TG, self.tg, "arn"), container_name="app", container_port=port)
                deps.append(ref("aws_lb_listener." + self.listener))
                self.allow(self.front, self.app, port)
            queues = self.deps(self.service, QUEUE) or self.groups[QUEUE]
            if queues:
                require(len(queues) == 1, SERVICE + ".queue")
                queue = queues[0]
                worker = "worker_" + self.task
                self.extra("aws_iam_role", worker, assume_role_policy=json.dumps(trust))
                policy = dict(Version="2012-10-17", Statement=[dict(Effect="Allow", Resource=link(QUEUE, queue, "arn"),
                    Action=["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility"])])
                self.extra("aws_iam_role_policy", worker, role=ref(f"aws_iam_role.{worker}.name"), policy=Template(json.dumps(policy)))
                task["depends_on"].append(ref(f"aws_iam_role_policy.{worker}"))
                task["task_role_arn"] = ref(f"aws_iam_role.{worker}.arn")
                container["environment"] = [dict(name="QUEUE_URL", value=link(QUEUE, queue, "url"))]
        task["container_definitions"] = Template(json.dumps([container]))
