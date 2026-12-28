"""Authored neutral AWS graphs with explicit Terraform/CloudFormation bindings."""

import json
from copy import deepcopy

import yaml
from blueprint_data import TYPE_PAIRS, CfnLoader, digest, read_hcl


def resource(identifier, kind, properties, depends_on=None):
    return {
        "id": identifier,
        "type": kind,
        "operation": "create",
        "properties": properties,
        "depends_on": depends_on or [],
    }


def parameter(name):
    return {"parameter": name}


def reference(identifier, attribute="id"):
    return {"resource": identifier, "attribute": attribute}


def authored_graphs():
    vpc = resource(
        "Vpc",
        "ec2.vpc",
        {
            "cidr_block": "10.42.0.0/16",
            "enable_dns_support": True,
            "enable_dns_hostnames": True,
        },
    )
    subnet = resource(
        "AppSubnet",
        "ec2.subnet",
        {
            "vpc": reference("Vpc"),
            "cidr_block": "10.42.1.0/24",
            "availability_zone": parameter("AvailabilityZoneA"),
            "map_public_ip_on_launch": False,
        },
        ["Vpc"],
    )
    security = resource(
        "AppSecurity",
        "ec2.security_group",
        {
            "vpc": reference("Vpc"),
            "description": "Isolated application security group",
            "ingress": [],
            "egress_ipv4_all": True,
        },
        ["Vpc"],
    )
    instance = resource(
        "AppInstance",
        "ec2.instance",
        {
            "image_id": parameter("AmiId"),
            "instance_type": "t3.micro",
            "subnet": reference("AppSubnet"),
            "security_group_ids": [reference("AppSecurity")],
        },
        ["AppSubnet", "AppSecurity"],
    )
    second_subnet = resource(
        "DbSubnetB",
        "ec2.subnet",
        {
            "vpc": reference("Vpc"),
            "cidr_block": "10.42.2.0/24",
            "availability_zone": parameter("AvailabilityZoneB"),
            "map_public_ip_on_launch": False,
        },
        ["Vpc"],
    )
    subnet_group = resource(
        "DbSubnets",
        "rds.subnet_group",
        {
            "description": "Private database subnets",
            "subnet_ids": [reference("AppSubnet"), reference("DbSubnetB")],
        },
        ["AppSubnet", "DbSubnetB"],
    )
    database = resource(
        "Database",
        "rds.instance",
        {
            "name": parameter("DbIdentifier"),
            "engine": "postgres",
            "instance_type": "db.t3.micro",
            "allocated_storage": 20,
            "username": parameter("DbUsername"),
            "password": parameter("DbPassword"),
            "subnet_group": reference("DbSubnets"),
            "security_group_ids": [reference("AppSecurity")],
            "multi_az": True,
            "public_access": False,
            "storage_encrypted": True,
            "backup_retention_days": 7,
            "deletion_protection": True,
            "snapshot_on_delete": True,
        },
        ["DbSubnets", "AppSecurity"],
    )
    return [
        ("isolated_vpc", [vpc]),
        ("private_subnet", [vpc, subnet]),
        ("isolated_instance", [vpc, subnet, security, instance]),
        (
            "private_versioned_bucket",
            [
                resource(
                    "DataBucket",
                    "s3.bucket",
                    {
                        "name": parameter("BucketName"),
                        "versioning": True,
                        "encryption": "AES256",
                        "block_public_access": True,
                    },
                )
            ],
        ),
        (
            "encrypted_queue_and_logs",
            [
                resource(
                    "Queue",
                    "sqs.queue",
                    {
                        "name": parameter("QueueName"),
                        "visibility_timeout_seconds": 60,
                        "message_retention_seconds": 86400,
                        "managed_encryption": True,
                    },
                ),
                resource(
                    "Logs",
                    "logs.group",
                    {"name": parameter("LogGroupName"), "retention_days": 14},
                ),
            ],
        ),
        (
            "notification_topic",
            [
                resource(
                    "Topic",
                    "sns.topic",
                    {
                        "name": parameter("TopicName"),
                        "display_name": "Application notifications",
                    },
                )
            ],
        ),
        (
            "private_multi_az_database",
            [vpc, subnet, second_subnet, security, subnet_group, database],
        ),
        (
            "recoverable_on_demand_table",
            [
                resource(
                    "Table",
                    "dynamodb.table",
                    {
                        "name": parameter("TableName"),
                        "billing_mode": "PAY_PER_REQUEST",
                        "hash_key": "pk",
                        "attributes": [{"name": "pk", "type": "S"}],
                        "point_in_time_recovery": True,
                        "managed_encryption": True,
                    },
                )
            ],
        ),
    ]


PROPERTIES = {
    "ec2.vpc": {
        "cidr_block": ("cidr_block", "CidrBlock"),
        "enable_dns_support": ("enable_dns_support", "EnableDnsSupport"),
        "enable_dns_hostnames": ("enable_dns_hostnames", "EnableDnsHostnames"),
    },
    "ec2.subnet": {
        "vpc": ("vpc_id", "VpcId"),
        "cidr_block": ("cidr_block", "CidrBlock"),
        "availability_zone": ("availability_zone", "AvailabilityZone"),
        "map_public_ip_on_launch": ("map_public_ip_on_launch", "MapPublicIpOnLaunch"),
    },
    "ec2.security_group": {
        "vpc": ("vpc_id", "VpcId"),
        "description": ("description", "GroupDescription"),
    },
    "ec2.instance": {
        "image_id": ("ami", "ImageId"),
        "instance_type": ("instance_type", "InstanceType"),
        "subnet": ("subnet_id", "SubnetId"),
        "security_group_ids": ("vpc_security_group_ids", "SecurityGroupIds"),
    },
    "s3.bucket": {"name": ("bucket", "BucketName")},
    "sqs.queue": {
        "name": ("name", "QueueName"),
        "visibility_timeout_seconds": (
            "visibility_timeout_seconds",
            "VisibilityTimeout",
        ),
        "message_retention_seconds": (
            "message_retention_seconds",
            "MessageRetentionPeriod",
        ),
        "managed_encryption": ("sqs_managed_sse_enabled", "SqsManagedSseEnabled"),
    },
    "logs.group": {
        "name": ("name", "LogGroupName"),
        "retention_days": ("retention_in_days", "RetentionInDays"),
    },
    "sns.topic": {
        "name": ("name", "TopicName"),
        "display_name": ("display_name", "DisplayName"),
    },
    "rds.subnet_group": {
        "description": ("description", "DBSubnetGroupDescription"),
        "subnet_ids": ("subnet_ids", "SubnetIds"),
    },
    "rds.instance": {
        "name": ("identifier", "DBInstanceIdentifier"),
        "engine": ("engine", "Engine"),
        "instance_type": ("instance_class", "DBInstanceClass"),
        "allocated_storage": ("allocated_storage", "AllocatedStorage"),
        "username": ("username", "MasterUsername"),
        "password": ("password", "MasterUserPassword"),
        "subnet_group": ("db_subnet_group_name", "DBSubnetGroupName"),
        "security_group_ids": ("vpc_security_group_ids", "VPCSecurityGroups"),
        "multi_az": ("multi_az", "MultiAZ"),
        "public_access": ("publicly_accessible", "PubliclyAccessible"),
        "storage_encrypted": ("storage_encrypted", "StorageEncrypted"),
        "backup_retention_days": ("backup_retention_period", "BackupRetentionPeriod"),
        "deletion_protection": ("deletion_protection", "DeletionProtection"),
    },
    "dynamodb.table": {
        "name": ("name", "TableName"),
        "billing_mode": ("billing_mode", "BillingMode"),
        "hash_key": ("hash_key", None),
    },
}


def parameter_names(resources):
    names = set()

    def walk(value):
        if isinstance(value, dict):
            if set(value) == {"parameter"}:
                names.add(value["parameter"])
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(resources)
    return sorted(names)


NESTED_BLOCKS = {
    "attribute",
    "point_in_time_recovery",
    "server_side_encryption",
    "versioning_configuration",
    "rule",
    "apply_server_side_encryption_by_default",
    "egress",
}


def hcl_value(value):
    if isinstance(value, str):
        if value.startswith("${") and value.endswith("}"):
            return value[2:-1]
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, dict):
        return (
            "{ "
            + ", ".join(
                json.dumps(key) + " = " + hcl_value(child)
                for key, child in value.items()
            )
            + " }"
        )
    if isinstance(value, list):
        return "[" + ", ".join(hcl_value(child) for child in value) + "]"
    return json.dumps(value)


def hcl_body(values, indent=2):
    lines = []
    for key, value in values.items():
        if key in NESTED_BLOCKS:
            for block in value if isinstance(value, list) else [value]:
                lines.extend(
                    [
                        " " * indent + key + " {",
                        hcl_body(block, indent + 2),
                        " " * indent + "}",
                    ]
                )
        else:
            lines.append(" " * indent + key + " = " + hcl_value(value))
    return "\n".join(lines)


def render_graph(resources, source_format, region="ap-southeast-1"):
    """Render a bounded authored subset; unsupported properties fail closed."""
    by_id = {row["id"]: row for row in resources}
    language_index = 0 if source_format == "terraform" else 1
    if source_format not in {"terraform", "cloudformation"}:
        raise ValueError("Unsupported target format")
    parameters = parameter_names(resources)
    if language_index == 0 and any(
        row["properties"].get("snapshot_on_delete") for row in resources
    ):
        parameters.append("FinalSnapshotId")

    def native_value(value):
        if isinstance(value, dict):
            if set(value) == {"parameter"}:
                return (
                    "${var." + value["parameter"] + "}"
                    if language_index == 0
                    else {"Ref": value["parameter"]}
                )
            if set(value) == {"resource", "attribute"}:
                target = by_id[value["resource"]]
                attribute = value["attribute"]
                # The RDS subnet group's ID is its name in both native APIs.
                if language_index == 0:
                    return (
                        "${"
                        + TYPE_PAIRS[target["type"]][0]
                        + "."
                        + target["id"]
                        + "."
                        + attribute
                        + "}"
                    )
                return (
                    {"Ref": target["id"]}
                    if attribute == "id"
                    else {
                        "Fn::GetAtt": [
                            target["id"],
                            "Arn" if attribute == "arn" else attribute,
                        ]
                    }
                )
            return {key: native_value(child) for key, child in value.items()}
        if isinstance(value, list):
            return [native_value(child) for child in value]
        return value

    native_resources, bindings = {}, []
    auxiliary = []
    for row in resources:
        kind, props = row["type"], row["properties"]
        properties = {}
        handled = set()
        for key, pair in PROPERTIES[kind].items():
            if key in props:
                if pair[language_index] is not None:
                    properties[pair[language_index]] = native_value(props[key])
                handled.add(key)
        if kind == "ec2.security_group" and "ingress" in props:
            if props["ingress"]:
                raise ValueError(
                    "Nonempty ingress needs a separately reviewed rule mapping"
                )
            properties[
                "ingress" if language_index == 0 else "SecurityGroupIngress"
            ] = []
            handled.add("ingress")
        if kind == "ec2.security_group" and "egress_ipv4_all" in props:
            if props["egress_ipv4_all"] is not True:
                raise ValueError("Only explicit all-IPv4 egress is supported")
            properties["egress" if language_index == 0 else "SecurityGroupEgress"] = (
                [
                    {
                        "protocol": "-1",
                        "from_port": 0,
                        "to_port": 0,
                        "cidr_blocks": ["0.0.0.0/0"],
                    }
                ]
                if language_index == 0
                else [{"IpProtocol": "-1", "CidrIp": "0.0.0.0/0"}]
            )
            handled.add("egress_ipv4_all")
        if kind == "s3.bucket":
            for field in ("versioning", "encryption", "block_public_access"):
                if field not in props:
                    continue
                handled.add(field)
                if language_index == 1:
                    if field == "versioning":
                        properties["VersioningConfiguration"] = {
                            "Status": "Enabled" if props[field] else "Suspended"
                        }
                    elif field == "encryption":
                        properties["BucketEncryption"] = {
                            "ServerSideEncryptionConfiguration": [
                                {
                                    "ServerSideEncryptionByDefault": {
                                        "SSEAlgorithm": props[field]
                                    }
                                }
                            ]
                        }
                    else:
                        properties["PublicAccessBlockConfiguration"] = {
                            name: props[field]
                            for name in (
                                "BlockPublicAcls",
                                "BlockPublicPolicy",
                                "IgnorePublicAcls",
                                "RestrictPublicBuckets",
                            )
                        }
                else:
                    bucket_ref = "${aws_s3_bucket." + row["id"] + ".id}"
                    if field == "versioning":
                        native_type, attrs = (
                            "aws_s3_bucket_versioning",
                            {
                                "bucket": bucket_ref,
                                "versioning_configuration": {
                                    "status": "Enabled" if props[field] else "Suspended"
                                },
                            },
                        )
                    elif field == "encryption":
                        native_type, attrs = (
                            "aws_s3_bucket_server_side_encryption_configuration",
                            {
                                "bucket": bucket_ref,
                                "rule": {
                                    "apply_server_side_encryption_by_default": {
                                        "sse_algorithm": props[field]
                                    }
                                },
                            },
                        )
                    else:
                        native_type, attrs = (
                            "aws_s3_bucket_public_access_block",
                            {
                                "bucket": bucket_ref,
                                **{
                                    name: props[field]
                                    for name in (
                                        "block_public_acls",
                                        "block_public_policy",
                                        "ignore_public_acls",
                                        "restrict_public_buckets",
                                    )
                                },
                            },
                        )
                    auxiliary.append((native_type, row["id"] + "_" + field, attrs))
        if kind == "dynamodb.table":
            handled |= {"attributes", "point_in_time_recovery", "managed_encryption"}
            if language_index == 0:
                properties["attribute"] = deepcopy(props["attributes"])
                properties["point_in_time_recovery"] = {
                    "enabled": props["point_in_time_recovery"]
                }
                properties["server_side_encryption"] = {
                    "enabled": props["managed_encryption"]
                }
            else:
                properties["AttributeDefinitions"] = [
                    {"AttributeName": item["name"], "AttributeType": item["type"]}
                    for item in props["attributes"]
                ]
                properties["KeySchema"] = [
                    {"AttributeName": props["hash_key"], "KeyType": "HASH"}
                ]
                properties["PointInTimeRecoverySpecification"] = {
                    "PointInTimeRecoveryEnabled": props["point_in_time_recovery"]
                }
                properties["SSESpecification"] = {
                    "SSEEnabled": props["managed_encryption"]
                }
        if kind == "rds.instance" and "snapshot_on_delete" in props:
            if props["snapshot_on_delete"] is not True:
                raise ValueError("Only snapshot-preserving RDS targets are supported")
            handled.add("snapshot_on_delete")
            if language_index == 0:
                properties.update(
                    skip_final_snapshot=False,
                    final_snapshot_identifier="${var.FinalSnapshotId}",
                )
        if set(props) - handled:
            raise ValueError(
                "Unsupported authored property: " + repr(set(props) - handled)
            )
        native_type = TYPE_PAIRS[kind][language_index]
        native_resources[row["id"]] = {"Type": native_type, "Properties": properties}
        if (
            kind == "rds.instance"
            and language_index == 1
            and props.get("snapshot_on_delete")
        ):
            native_resources[row["id"]].update(
                DeletionPolicy="Snapshot", UpdateReplacePolicy="Snapshot"
            )
        if row["depends_on"] and language_index == 1:
            native_resources[row["id"]]["DependsOn"] = row["depends_on"]
        bindings.append(
            {
                "resource_id": row["id"],
                "native_type": native_type,
                "native_id": row["id"],
            }
        )
    if language_index == 1:
        parameter_defs = {
            name: {
                "Type": "AWS::EC2::Image::Id" if name == "AmiId" else "String",
                **({"NoEcho": True} if name == "DbPassword" else {}),
            }
            for name in parameters
        }
        template = {
            "AWSTemplateFormatVersion": "2010-09-09",
            "Description": "Authored MAGI blueprint bridge; native validation tracked separately",
            "Parameters": parameter_defs,
            "Resources": native_resources,
        }
        code = json.dumps(template, ensure_ascii=False, indent=2) + "\n"
        yaml.load(code, Loader=CfnLoader)
        files = {"template.json": code}
    else:
        blocks = {}
        for binding in bindings:
            props = native_resources[binding["resource_id"]]["Properties"]
            dependencies = by_id[binding["resource_id"]]["depends_on"]
            if dependencies:
                props["depends_on"] = [
                    "${" + TYPE_PAIRS[by_id[name]["type"]][0] + "." + name + "}"
                    for name in dependencies
                ]
            blocks.setdefault(binding["native_type"], {})[binding["native_id"]] = props
        for native_type, name, props in auxiliary:
            blocks.setdefault(native_type, {})[name] = props
        parts = [
            'terraform {\n  required_providers {\n    aws = {\n      source = "hashicorp/aws"\n      version = "= 6.36.0"\n    }\n  }\n}',
            'provider "aws" {\n  region = ' + hcl_value(region) + "\n}",
        ]
        for name in parameters:
            parts.append(
                'variable "'
                + name
                + '" {\n  type = string\n'
                + ("  sensitive = true\n" if name == "DbPassword" else "")
                + "}"
            )
        for native_type, names in blocks.items():
            for name, props in names.items():
                parts.append(
                    'resource "'
                    + native_type
                    + '" "'
                    + name
                    + '" {\n'
                    + hcl_body(props)
                    + "\n}"
                )
        code = "\n\n".join(parts) + "\n"
        read_hcl(code)
        files = {"main.tf": code}
    return {
        "files": files,
        "parameters": parameters,
        "bindings": bindings,
        "auxiliary_resource_count": len(auxiliary),
        "region": region,
    }


def bridge_seeds():
    seeds = []
    for name, resources in authored_graphs():
        for fmt in ("terraform", "cloudformation"):
            project = render_graph(resources, fmt)
            seeds.append(
                {
                    "id": "bridge-" + name + "-" + fmt,
                    "source_format": fmt,
                    "source_region": "ap-southeast-1",
                    "artifact_scope": "project" if fmt == "terraform" else "template",
                    "files": project["files"],
                    "source_graph": {
                        "resources": deepcopy(resources),
                        "parameters": project["parameters"],
                        "source_format": fmt,
                    },
                    "provenance": {
                        "origin": "agent_authored_neutral_bridge_v1",
                        "source_revision": digest(resources),
                        "source_code_sha256": digest(project["files"]),
                        "declared_code_license": "MIT (project)",
                        "dataset_license": "project-authored synthetic",
                        "independent_human_review": False,
                        "cross_format_pair": name,
                    },
                    "family": "bridge-v1:" + name,
                    "fingerprint": digest(project["files"]),
                    "bridge_bindings": project["bindings"],
                    "checks": {
                        "parse": "PASS",
                        "native_validate": "NOT_RUN",
                        "deploy": "NOT_RUN",
                    },
                }
            )
    return seeds


def verify_bridge(seed):
    project = render_graph(seed["source_graph"]["resources"], seed["source_format"])
    if project["files"] != seed["files"]:
        raise ValueError(
            "Authored bridge source does not match its immutable neutral graph"
        )
    return {
        "resources": deepcopy(seed["source_graph"]["resources"]),
        "parameters": project["parameters"],
        "source_format": seed["source_format"],
    }
