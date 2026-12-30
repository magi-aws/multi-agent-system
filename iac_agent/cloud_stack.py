"""Project an accepted blueprint document into CloudFormation. Anything not listed here is refused, never dropped."""

import json
import re

import yaml

REF = re.compile(r"\$\{(aws_\w+)\.(\w+)(?:\[(\d+|count\.index)\])?(?:\.(\w+))?\}")
ZONE = re.compile(r"\$\{data\.aws_availability_zones\.available\.names\[(\d+)\]\}")
IMAGE = "${data.aws_ssm_parameter.al2023.value}"
# Attributes that are not what Ref returns.
ATTRIBUTES = {
    ("aws_launch_template", "latest_version"): "LatestVersionNumber",
    ("aws_security_group", "id"): "GroupId", ("aws_eip", "id"): "AllocationId", ("aws_iam_role", "arn"): "Arn",
    ("aws_ecs_cluster", "arn"): "Arn", ("aws_sqs_queue", "arn"): "Arn", ("aws_s3_bucket", "arn"): "Arn",
    ("aws_dynamodb_table", "arn"): "Arn", ("aws_cloudwatch_log_group", "arn"): "Arn",
}
PLAIN = {("aws_autoscaling_group", "name"), ("aws_sqs_queue", "url"), ("aws_iam_role", "name"), ("aws_iam_instance_profile", "name"),
         ("aws_db_subnet_group", "name"), ("aws_cloudwatch_log_group", "name"), ("aws_ecs_cluster", "name"),
         ("aws_lb", "arn"), ("aws_lb_target_group", "arn"), ("aws_ecs_task_definition", "arn"), ("aws_iam_policy", "arn"),
         ("aws_s3_bucket", "bucket"), ("aws_dynamodb_table", "name")}
# Terraform attribute -> CloudFormation property, when the value carries over unchanged.
SIMPLE = {
    "aws_vpc_endpoint": ("EC2::VPCEndpoint", dict(vpc_id="VpcId", service_name="ServiceName",
        vpc_endpoint_type="VpcEndpointType", private_dns_enabled="PrivateDnsEnabled", security_group_ids="SecurityGroupIds",
        subnet_ids="SubnetIds", route_table_ids="RouteTableIds")),
    "aws_launch_template": ("EC2::LaunchTemplate", {}),
    "aws_autoscaling_group": ("AutoScaling::AutoScalingGroup", dict(min_size="MinSize", max_size="MaxSize",
        desired_capacity="DesiredCapacity", vpc_zone_identifier="VPCZoneIdentifier", target_group_arns="TargetGroupARNs",
        health_check_type="HealthCheckType", health_check_grace_period="HealthCheckGracePeriod")),
    "aws_autoscaling_policy": ("AutoScaling::ScalingPolicy", dict(autoscaling_group_name="AutoScalingGroupName", policy_type="PolicyType")),
    "aws_vpc": ("EC2::VPC", dict(cidr_block="CidrBlock", enable_dns_support="EnableDnsSupport", enable_dns_hostnames="EnableDnsHostnames")),
    "aws_subnet": ("EC2::Subnet", dict(vpc_id="VpcId", cidr_block="CidrBlock", availability_zone="AvailabilityZone",
                                       map_public_ip_on_launch="MapPublicIpOnLaunch")),
    "aws_route_table": ("EC2::RouteTable", dict(vpc_id="VpcId")),
    "aws_route": ("EC2::Route", dict(route_table_id="RouteTableId", destination_cidr_block="DestinationCidrBlock",
                                     gateway_id="GatewayId", nat_gateway_id="NatGatewayId")),
    "aws_route_table_association": ("EC2::SubnetRouteTableAssociation", dict(subnet_id="SubnetId", route_table_id="RouteTableId")),
    "aws_nat_gateway": ("EC2::NatGateway", dict(subnet_id="SubnetId", allocation_id="AllocationId", connectivity_type="ConnectivityType")),
    "aws_lb": ("ElasticLoadBalancingV2::LoadBalancer", dict(name="Name", load_balancer_type="Type", subnets="Subnets",
                                                              security_groups="SecurityGroups")),
    "aws_lb_target_group": ("ElasticLoadBalancingV2::TargetGroup", dict(name="Name", port="Port", protocol="Protocol", vpc_id="VpcId",
                                                                         target_type="TargetType")),
    "aws_lb_listener": ("ElasticLoadBalancingV2::Listener", dict(port="Port", protocol="Protocol", load_balancer_arn="LoadBalancerArn",
                                                                  ssl_policy="SslPolicy")),
    "aws_db_instance": ("RDS::DBInstance", dict(engine="Engine", engine_version="EngineVersion", identifier="DBInstanceIdentifier",
        instance_class="DBInstanceClass", storage_type="StorageType", storage_encrypted="StorageEncrypted", multi_az="MultiAZ",
        publicly_accessible="PubliclyAccessible", deletion_protection="DeletionProtection", username="MasterUsername",
        manage_master_user_password="ManageMasterUserPassword", backup_retention_period="BackupRetentionPeriod",
        db_subnet_group_name="DBSubnetGroupName", vpc_security_group_ids="VPCSecurityGroups", availability_zone="AvailabilityZone")),
    "aws_ecs_cluster": ("ECS::Cluster", dict(name="ClusterName")),
    "aws_ecs_task_definition": ("ECS::TaskDefinition", dict(family="Family", cpu="Cpu", memory="Memory", network_mode="NetworkMode",
        requires_compatibilities="RequiresCompatibilities", execution_role_arn="ExecutionRoleArn", task_role_arn="TaskRoleArn")),
    "aws_ecs_service": ("ECS::Service", dict(name="ServiceName", desired_count="DesiredCount", launch_type="LaunchType",
        cluster="Cluster", task_definition="TaskDefinition", health_check_grace_period_seconds="HealthCheckGracePeriodSeconds")),
    "aws_cloudwatch_log_group": ("Logs::LogGroup", dict(name="LogGroupName", retention_in_days="RetentionInDays")),
    "aws_sqs_queue": ("SQS::Queue", dict(name="QueueName", sqs_managed_sse_enabled="SqsManagedSseEnabled")),
    "aws_cloudwatch_metric_alarm": ("CloudWatch::Alarm", dict(alarm_name="AlarmName", namespace="Namespace", metric_name="MetricName",
        statistic="Statistic", period="Period", evaluation_periods="EvaluationPeriods", threshold="Threshold",
        comparison_operator="ComparisonOperator")),
    "aws_iam_role": ("IAM::Role", dict(name="RoleName")),
    "aws_iam_instance_profile": ("IAM::InstanceProfile", dict(name="InstanceProfileName")),
    "aws_iam_role_policy": ("IAM::Policy", dict()),
    "aws_dynamodb_table": ("DynamoDB::Table", dict(name="TableName", billing_mode="BillingMode")),
    "aws_db_subnet_group": ("RDS::DBSubnetGroup", dict(name="DBSubnetGroupName", subnet_ids="SubnetIds")),
    "aws_internet_gateway": ("EC2::InternetGateway", dict()),
    "aws_eip": ("EC2::EIP", dict(domain="Domain")),
    "aws_security_group": ("EC2::SecurityGroup", dict(name="GroupName", vpc_id="VpcId", description="GroupDescription")),
    "aws_instance": ("EC2::Instance", dict(instance_type="InstanceType", availability_zone="AvailabilityZone", key_name="KeyName",
                                           user_data_replace_on_change=None)),
    "aws_s3_bucket": ("S3::Bucket", dict(bucket="BucketName")),
}
# Folded into the resource they configure.
MERGED = {"aws_s3_bucket_public_access_block", "aws_s3_bucket_server_side_encryption_configuration", "aws_s3_bucket_versioning",
          "aws_iam_role_policy_attachment", "aws_lb_target_group_attachment", "aws_security_group_rule"}


class Uncovered(ValueError):
    pass


def need(ok, what):
    if not ok:
        raise Uncovered(what)


def clean(value):
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if k != "__is_block__"}
    return [clean(v) for v in value] if isinstance(value, list) else value


def supported(document):
    try:
        return stack(document)
    except Uncovered:
        return None


def stack(document):
    resources = clean(document["resource"])
    need(set(resources) <= set(SIMPLE) | MERGED, "resource type")
    data = document.get("data", {})
    need(set(data) <= {"aws_availability_zones", "aws_ssm_parameter"} and set(document) <= {"terraform", "provider", "resource", "data"}, "document")
    names, used, out, parameters = {}, set(), {}, {}

    def many(kind, name):
        count = resources[kind][name].get("count")
        need(count is None or type(count) is int and 0 < count <= 20, "count")
        return count

    for kind, group in resources.items():
        if kind in MERGED:
            continue
        for name in group:
            base = "".join(w[:1].upper() + w[1:] for w in re.split(r"[^A-Za-z0-9]+", name))
            short = SIMPLE[kind][0].split("::")[1]
            logical = next(x for x in (base, base + short, *(f"{base}{short}{i}" for i in range(2, 200)))
                           if x not in used and x[:1].isalpha())
            used.add(logical)
            names[kind, name] = logical

    def point(kind, name, index, attribute, position):
        need((kind, name) in names, "reference")
        logical = names[kind, name]
        if index is not None:
            logical += str((position if index == "count.index" else int(index)) + 1)
        if (kind, attribute) in ATTRIBUTES:
            return {"Fn::GetAtt": [logical, ATTRIBUTES[kind, attribute]]}
        need(attribute == "id" or (kind, attribute) in PLAIN, f"{kind}.{attribute}")
        return {"Ref": logical}

    def value(v, position=0):
        if isinstance(v, dict):
            return {k: value(x, position) for k, x in v.items()}
        if isinstance(v, list):
            return [value(x, position) for x in v]
        if not isinstance(v, str) or "${" not in v:
            return v
        if zone := ZONE.fullmatch(v):
            return {"Fn::Select": [int(zone[1]), {"Fn::GetAZs": ""}]}
        if v == IMAGE:
            parameters["LatestAmazonLinux"] = {"Type": "AWS::SSM::Parameter::Value<AWS::EC2::Image::Id>",
                                               "Default": data["aws_ssm_parameter"]["al2023"]["name"]}
            return {"Ref": "LatestAmazonLinux"}
        if v.startswith("${aws_s3_bucket.") and v.endswith(".arn}/*"):
            return {"Fn::Join": ["", [value(v[:-2]), "/*"]]}
        found = REF.fullmatch(v)
        need(found, "expression")
        return point(*found.groups(), position)

    def rule(r, direction):
        need(set(r) <= {"protocol", "from_port", "to_port", "cidr_blocks", "description", "ipv6_cidr_blocks", "prefix_list_ids",
                        "security_groups", "self"} and not any(r.get(k) for k in ("ipv6_cidr_blocks", "prefix_list_ids", "security_groups", "self")),
             "security group rule")
        return [dict(IpProtocol=r["protocol"], FromPort=r["from_port"], ToPort=r["to_port"], CidrIp=c) for c in r["cidr_blocks"]]

    def after(body):
        """depends_on as logical names. A gateway only works once it is attached, so wait for the attachment."""
        waits = []
        for item in body.get("depends_on", []):
            kind, name = REF.fullmatch(item).group(1, 2)
            if kind in ("aws_iam_role_policy_attachment",):
                name, kind = REF.fullmatch(resources[kind][name]["role"]).group(2), "aws_iam_role"
            if kind == "aws_security_group_rule":
                waits += rules[name]
                continue
            logical = names[kind, name]
            waits.append(logical + "Attachment" if kind == "aws_internet_gateway" else logical)
        return sorted(set(waits))

    def emit(logical, kind, properties, body=None, **extra):
        need(logical not in out, "logical name")
        out[logical] = {"Type": "AWS::" + kind, **({"DependsOn": waits} if body and (waits := after(body)) else {}), **extra}
        if properties:
            out[logical]["Properties"] = properties
        return out[logical]

    def merged(kind, field, target):
        rows = [b for b in resources.get(kind, {}).values() if REF.fullmatch(b[field]).group(1, 2) == target]
        return rows

    # Named before anything is emitted, because a service may have to wait for its rules.
    rules = {name: [] for name in resources.get("aws_security_group_rule", {})}
    for name, r in resources.get("aws_security_group_rule", {}).items():
        base = "".join(w[:1].upper() + w[1:] for w in re.split(r"[^A-Za-z0-9]+", name)) + "Rule"
        need(set(r) <= {"type", "protocol", "from_port", "to_port", "security_group_id", "cidr_blocks", "source_security_group_id", "self"}, "rule")
        group = value(r["security_group_id"])
        peers = [dict(CidrIp=c) for c in r.get("cidr_blocks", [])]
        if r.get("self"):
            peers.append({("SourceSecurityGroupId" if r["type"] == "ingress" else "DestinationSecurityGroupId"): group})
        if "source_security_group_id" in r:
            peers.append({("SourceSecurityGroupId" if r["type"] == "ingress" else "DestinationSecurityGroupId"):
                          value(r["source_security_group_id"])})
        need(peers, "rule without a peer")
        for i, peer in enumerate(peers):
            logical = base + (str(i + 1) if len(peers) > 1 else "")
            rules[name].append(logical)
            emit(logical, "EC2::SecurityGroupIngress" if r["type"] == "ingress" else "EC2::SecurityGroupEgress",
                 dict(GroupId=group, IpProtocol=r["protocol"], FromPort=r["from_port"], ToPort=r["to_port"], **peer))

    for kind, group in resources.items():
        if kind in MERGED:
            continue
        service, fields = SIMPLE[kind]
        for name, body in group.items():
            logical, handled = names[kind, name], {"depends_on", "tags", "count"}
            count = many(kind, name)
            need(count is None or kind == "aws_instance", "count")

            def take(key, default=None):
                handled.add(key)
                return body.get(key, default)

            for position in range(count or 1):
                p = {fields[k]: value(v, position) for k, v in body.items() if fields.get(k)}
                handled |= set(fields)
                extra = {}
                if kind == "aws_internet_gateway":
                    handled.add("vpc_id")
                    emit(logical + "Attachment", "EC2::VPCGatewayAttachment", dict(InternetGatewayId={"Ref": logical}, VpcId=value(body["vpc_id"])))
                elif kind == "aws_route" and "gateway_id" in body:
                    extra["DependsOn"] = [names[REF.fullmatch(body["gateway_id"]).group(1, 2)] + "Attachment"]
                elif kind == "aws_eip":
                    p["Domain"] = "vpc"
                    need(not take("instance"), "eip.instance")
                elif kind == "aws_security_group":
                    p.setdefault("GroupDescription", "Managed by CloudFormation")
                    ingress = [x for r in take("ingress", []) for x in rule(r, "ingress")]
                    # Without an explicit egress rule CloudFormation allows everything, while Terraform allows nothing.
                    egress = [x for r in take("egress", []) for x in rule(r, "egress")] or [
                        dict(IpProtocol="-1", CidrIp="127.0.0.1/32", Description="Block default outbound access")]
                    p.update(SecurityGroupEgress=egress, **({"SecurityGroupIngress": ingress} if ingress else {}))
                elif kind == "aws_launch_template":
                    interface = take("network_interfaces")
                    disk = take("block_device_mappings")
                    ebs = disk["ebs"]
                    data_block = dict(ImageId=value(take("image_id")), InstanceType=take("instance_type"),
                        MetadataOptions=dict(HttpTokens=take("metadata_options")["http_tokens"]),
                        NetworkInterfaces=[dict(DeviceIndex=0, Groups=value(interface["security_groups"]),
                                                AssociatePublicIpAddress=interface["associate_public_ip_address"])],
                        BlockDeviceMappings=[dict(DeviceName=disk["device_name"], Ebs=dict(
                            Encrypted=ebs["encrypted"], VolumeType=ebs["volume_type"],
                            **({"VolumeSize": ebs["volume_size"]} if "volume_size" in ebs else {})))])
                    if profile := take("iam_instance_profile"):
                        data_block["IamInstanceProfile"] = dict(Name=value(profile["name"]))
                    p["LaunchTemplateData"] = data_block
                elif kind == "aws_autoscaling_group":
                    template = take("launch_template")
                    p["LaunchTemplate"] = dict(LaunchTemplateId=value(template["id"]), Version=value(template["version"]))
                    refresh = take("instance_refresh")
                    need(refresh["strategy"] == "Rolling", "refresh")
                    extra["UpdatePolicy"] = dict(AutoScalingRollingUpdate=dict(MaxBatchSize=1,
                        MinInstancesInService=body["min_size"] * refresh["preferences"]["min_healthy_percentage"] // 100))
                elif kind == "aws_autoscaling_policy":
                    take("name")
                    tracking = take("target_tracking_configuration")
                    p["TargetTrackingConfiguration"] = dict(TargetValue=tracking["target_value"],
                        PredefinedMetricSpecification=dict(PredefinedMetricType=tracking["predefined_metric_specification"]["predefined_metric_type"]))
                elif kind == "aws_instance":
                    p.update(ImageId=value(take("ami")), MetadataOptions={
                        {"http_tokens": "HttpTokens", "http_put_response_hop_limit": "HttpPutResponseHopLimit"}[k]: v
                        for k, v in take("metadata_options", {}).items()})
                    p["NetworkInterfaces"] = [dict(DeviceIndex="0", SubnetId=value(take("subnet_id")),
                        AssociatePublicIpAddress=take("associate_public_ip_address", False), GroupSet=value(take("vpc_security_group_ids", [])))]
                    disk = take("root_block_device", {})
                    need(set(disk) <= {"encrypted", "volume_size", "volume_type"} and (not disk or body["ami"] == IMAGE), "root disk")
                    if disk:
                        p["BlockDeviceMappings"] = [dict(DeviceName="/dev/xvda", Ebs={
                            {"encrypted": "Encrypted", "volume_size": "VolumeSize", "volume_type": "VolumeType"}[k]: v for k, v in disk.items()})]
                    if data_text := take("user_data"):
                        need("${" not in data_text, "user_data")
                        p["UserData"] = {"Fn::Base64": data_text}
                    if profile := take("iam_instance_profile"):
                        p["IamInstanceProfile"] = value(profile)
                elif kind == "aws_lb":
                    p["Scheme"] = "internal" if take("internal") else "internet-facing"
                    if "enable_deletion_protection" in body:
                        p["LoadBalancerAttributes"] = [dict(Key="deletion_protection.enabled", Value=str(take("enable_deletion_protection")).lower())]
                elif kind == "aws_lb_target_group":
                    check = take("health_check", {})
                    p.update({{"protocol": "HealthCheckProtocol", "path": "HealthCheckPath"}[k]: v for k, v in check.items()})
                    targets = []
                    for a in merged("aws_lb_target_group_attachment", "target_group_arn", (kind, name)):
                        need(set(a) <= {"target_group_arn", "target_id", "port", "count"}, "attachment")
                        targets += [dict(Id=value(a["target_id"], i), Port=a["port"]) for i in range(a.get("count", 1))]
                    if targets:
                        p["Targets"] = targets
                elif kind == "aws_lb_listener":
                    action = take("default_action")
                    need(set(action) == {"type", "target_group_arn"} and action["type"] == "forward", "listener action")
                    p["DefaultActions"] = [dict(Type="forward", TargetGroupArn=value(action["target_group_arn"]))]
                    if certificate := take("certificate_arn"):
                        p["Certificates"] = [dict(CertificateArn=certificate)]
                elif kind == "aws_db_subnet_group":
                    p["DBSubnetGroupDescription"] = "Private subnets for the database"
                elif kind == "aws_db_instance":
                    p.update(AllocatedStorage=str(take("allocated_storage")), Port=str(take("port")))
                    if p.get("MultiAZ"):
                        p.pop("AvailabilityZone", None)
                    take("final_snapshot_identifier")
                    policy = "Delete" if take("skip_final_snapshot") else "Snapshot"
                    extra.update(DeletionPolicy=policy, UpdateReplacePolicy=policy)
                elif kind == "aws_ecs_task_definition":
                    text = json.loads(take("container_definitions"))
                    p["ContainerDefinitions"] = [containers(c, value) for c in text]
                elif kind == "aws_ecs_service":
                    network = take("network_configuration")
                    need(set(network) == {"subnets", "security_groups", "assign_public_ip"}, "network_configuration")
                    p["NetworkConfiguration"] = {"AwsvpcConfiguration": dict(Subnets=value(network["subnets"]),
                        SecurityGroups=value(network["security_groups"]), AssignPublicIp="ENABLED" if network["assign_public_ip"] else "DISABLED")}
                    if lb := take("load_balancer"):
                        p["LoadBalancers"] = [dict(TargetGroupArn=value(lb["target_group_arn"]), ContainerName=lb["container_name"],
                                                   ContainerPort=lb["container_port"])]
                elif kind == "aws_sqs_queue":
                    if take("fifo_queue"):
                        p["FifoQueue"] = True
                elif kind == "aws_cloudwatch_metric_alarm":
                    if dimensions := take("dimensions"):
                        p["Dimensions"] = [dict(Name=k, Value=value(v)) for k, v in dimensions.items()]
                elif kind == "aws_iam_role":
                    need(not take("name_prefix"), "role name")
                    p["AssumeRolePolicyDocument"] = json.loads(take("assume_role_policy"))
                    attached = merged("aws_iam_role_policy_attachment", "role", (kind, name))
                    if attached:
                        p["ManagedPolicyArns"] = [value(a["policy_arn"]) for a in attached]
                elif kind == "aws_iam_instance_profile":
                    p["Roles"] = [value(take("role"))]
                elif kind == "aws_iam_role_policy":
                    take("name")
                    p.update(PolicyName=body.get("name", logical), Roles=[value(take("role"))],
                             PolicyDocument=value(json.loads(take("policy"))))
                elif kind == "aws_s3_bucket":
                    take("bucket_prefix")  # CloudFormation already makes an unnamed bucket unique.
                    bucket(p, name, merged)
                elif kind == "aws_dynamodb_table":
                    p["AttributeDefinitions"] = [dict(AttributeName=a["name"], AttributeType=a["type"]) for a in take("attribute")]
                    p["KeySchema"] = [dict(AttributeName=take(k), KeyType=t) for k, t in (("hash_key", "HASH"), ("range_key", "RANGE")) if body.get(k)]
                    if ttl := take("ttl"):
                        p["TimeToLiveSpecification"] = dict(AttributeName=ttl[0]["attribute_name"], Enabled=ttl[0]["enabled"])
                    if recovery := take("point_in_time_recovery"):
                        p["PointInTimeRecoverySpecification"] = dict(PointInTimeRecoveryEnabled=recovery[0]["enabled"])
                    if encryption := take("server_side_encryption"):
                        p["SSESpecification"] = dict(SSEEnabled=encryption[0]["enabled"])
                    if body.get("read_capacity"):
                        p["ProvisionedThroughput"] = dict(ReadCapacityUnits=take("read_capacity"), WriteCapacityUnits=take("write_capacity"))
                if "tags" in body and kind not in ("aws_route", "aws_ecs_cluster"):
                    p["Tags"] = [dict(Key=k, Value=v) for k, v in body["tags"].items()]
                need(set(body) <= handled, f"{kind}.{'/'.join(sorted(set(body) - handled))}")
                need("tags" not in body or kind not in ("aws_ecs_cluster",) and "Tags" in p, "tags")
                made = emit(logical + (str(position + 1) if count else ""), service, p, body)
                if "DependsOn" in made:  # A reference already makes CloudFormation wait.
                    text = json.dumps(p)
                    made["DependsOn"] = [w for w in made["DependsOn"] if f'"Ref": "{w}"' not in text and f'"Fn::GetAtt": ["{w}"' not in text]
                    if not made["DependsOn"]:
                        del made["DependsOn"]
                for key, v in extra.items():
                    made[key] = sorted({*made.get(key, []), *v}) if key == "DependsOn" else v
    region = document["provider"]["aws"]["region"]
    result = {"AWSTemplateFormatVersion": "2010-09-09", "Description": f"AWS Region {region}"}
    if parameters:
        result["Parameters"] = parameters
    result["Resources"] = out
    return yaml.dump(result, Dumper=Plain, sort_keys=False, width=120)


class Plain(yaml.SafeDumper):
    """Repeat values instead of writing YAML anchors, which are hard to read in a template."""

    def ignore_aliases(self, _):
        return True


def containers(c, value):
    known = {"name": "Name", "image": "Image", "essential": "Essential"}
    need(set(c) <= {*known, "portMappings", "logConfiguration", "environment"}, "container")
    out = {known[k]: v for k, v in c.items() if k in known}
    if "portMappings" in c:
        out["PortMappings"] = [dict(ContainerPort=m["containerPort"]) for m in c["portMappings"]]
    if "logConfiguration" in c:
        out["LogConfiguration"] = dict(LogDriver=c["logConfiguration"]["logDriver"], Options=value(c["logConfiguration"]["options"]))
    if "environment" in c:
        out["Environment"] = [dict(Name=e["name"], Value=value(e["value"])) for e in c["environment"]]
    return out


def bucket(p, name, merged):
    target = ("aws_s3_bucket", name)
    for b in merged("aws_s3_bucket_public_access_block", "bucket", target):
        p["PublicAccessBlockConfiguration"] = dict(BlockPublicAcls=b["block_public_acls"], BlockPublicPolicy=b["block_public_policy"],
            IgnorePublicAcls=b["ignore_public_acls"], RestrictPublicBuckets=b["restrict_public_buckets"])
    for b in merged("aws_s3_bucket_server_side_encryption_configuration", "bucket", target):
        rule = b["rule"]["apply_server_side_encryption_by_default"]
        need(set(rule) == {"sse_algorithm"}, "bucket encryption")
        p["BucketEncryption"] = {"ServerSideEncryptionConfiguration": [{"ServerSideEncryptionByDefault": {"SSEAlgorithm": rule["sse_algorithm"]}}]}
    for b in merged("aws_s3_bucket_versioning", "bucket", target):
        status = b["versioning_configuration"]
        status = (status[0] if isinstance(status, list) else status)["status"]
        if status != "Disabled":
            p["VersioningConfiguration"] = {"Status": status}
