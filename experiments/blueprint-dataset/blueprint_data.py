"""Format-neutral AWS resource graphs, evidence validation and source parsing."""

import hashlib
import json
import re
from copy import deepcopy
from typing import Any

import hcl2
import yaml
from jsonschema import Draft202012Validator

TYPE_PAIRS = {
    "ec2.instance": ("aws_instance", "AWS::EC2::Instance"),
    "ec2.vpc": ("aws_vpc", "AWS::EC2::VPC"),
    "ec2.subnet": ("aws_subnet", "AWS::EC2::Subnet"),
    "ec2.security_group": ("aws_security_group", "AWS::EC2::SecurityGroup"),
    "ec2.internet_gateway": ("aws_internet_gateway", "AWS::EC2::InternetGateway"),
    "s3.bucket": ("aws_s3_bucket", "AWS::S3::Bucket"),
    "sqs.queue": ("aws_sqs_queue", "AWS::SQS::Queue"),
    "sns.topic": ("aws_sns_topic", "AWS::SNS::Topic"),
    "rds.instance": ("aws_db_instance", "AWS::RDS::DBInstance"),
    "rds.subnet_group": ("aws_db_subnet_group", "AWS::RDS::DBSubnetGroup"),
    "dynamodb.table": ("aws_dynamodb_table", "AWS::DynamoDB::Table"),
    "lambda.function": ("aws_lambda_function", "AWS::Lambda::Function"),
    "iam.role": ("aws_iam_role", "AWS::IAM::Role"),
    "logs.group": ("aws_cloudwatch_log_group", "AWS::Logs::LogGroup"),
    "cloudwatch.alarm": ("aws_cloudwatch_metric_alarm", "AWS::CloudWatch::Alarm"),
    "efs.filesystem": ("aws_efs_file_system", "AWS::EFS::FileSystem"),
}
NATIVE_TYPES = {
    native: canonical for canonical, pair in TYPE_PAIRS.items() for native in pair
}
ALIASES = {
    "ImageId": "image_id",
    "ami": "image_id",
    "DBInstanceClass": "instance_type",
    "instance_class": "instance_type",
    "DBInstanceIdentifier": "name",
    "identifier": "name",
    "BucketName": "name",
    "bucket": "name",
    "QueueName": "name",
    "TopicName": "name",
    "FunctionName": "name",
    "RoleName": "name",
    "LogGroupName": "name",
    "TableName": "name",
    "VpcId": "vpc",
    "vpc_id": "vpc",
    "SubnetId": "subnet",
    "subnet_id": "subnet",
    "DBName": "database_name",
    "db_name": "database_name",
    "SecurityGroupIngress": "ingress",
    "SecurityGroupEgress": "egress",
}


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def object_schema(properties: dict, required=None):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties) if required is None else required,
        "additionalProperties": False,
    }


TEXT = {"type": "string", "minLength": 1}
STRINGS = {"type": "array", "items": TEXT, "uniqueItems": True}
JSON_VALUE = {"type": ["string", "number", "boolean", "array", "object", "null"]}
RESOURCE_SCHEMA = object_schema(
    {
        "id": TEXT,
        "type": {"enum": sorted(TYPE_PAIRS)},
        "operation": {"enum": ["create", "update", "reference", "unspecified"]},
        "properties": {"type": "object", "additionalProperties": JSON_VALUE},
        "depends_on": STRINGS,
    }
)
EVIDENCE_SCHEMA = object_schema({"path": TEXT, "source": TEXT, "quote": TEXT})
BLUEPRINT_SCHEMA = object_schema(
    {
        "version": {"const": "magi.aws-blueprint.v1"},
        "intent": {"enum": ["create", "modify", "inspect", "clarify"]},
        "cloud": {"const": "aws"},
        "output_format": {"enum": ["terraform", "cloudformation", "unspecified"]},
        "region": {"type": ["string", "null"]},
        "resources": {"type": "array", "items": RESOURCE_SCHEMA},
        "observed_resources": {"type": "array", "items": RESOURCE_SCHEMA},
        "constraints": {"type": "object", "additionalProperties": JSON_VALUE},
        "evidence": {"type": "array", "items": EVIDENCE_SCHEMA},
        "questions": {
            "type": "array",
            "items": object_schema(
                {"path": TEXT, "question": TEXT, "blocking": {"type": "boolean"}}
            ),
        },
        "conflicts": {
            "type": "array",
            "items": object_schema(
                {
                    "path": TEXT,
                    "values": {"type": "array", "items": JSON_VALUE, "minItems": 2},
                    "evidence": {
                        "type": "array",
                        "items": EVIDENCE_SCHEMA,
                        "minItems": 2,
                    },
                }
            ),
        },
        "proposals": {
            "type": "array",
            "items": object_schema({"path": TEXT, "value": JSON_VALUE, "reason": TEXT}),
        },
        "ready": {"type": "boolean"},
    }
)
BLUEPRINT_SCHEMA["$schema"] = "https://json-schema.org/draft/2020-12/schema"


def empty_blueprint() -> dict:
    return {
        "version": "magi.aws-blueprint.v1",
        "intent": "clarify",
        "cloud": "aws",
        "output_format": "unspecified",
        "region": None,
        "resources": [],
        "observed_resources": [],
        "constraints": {},
        "evidence": [],
        "questions": [],
        "conflicts": [],
        "proposals": [],
        "ready": False,
    }


def pointer_get(value: Any, pointer: str):
    if not pointer.startswith("/"):
        raise ValueError("Evidence path must be a JSON pointer")
    for token in pointer[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        value = value[int(token)] if isinstance(value, list) else value[token]
    return value


def validate_blueprint(
    blueprint: dict, conversation: list[dict] | None = None, files: dict | None = None
) -> dict:
    errors = list(Draft202012Validator(BLUEPRINT_SCHEMA).iter_errors(blueprint))
    if errors:
        raise ValueError(
            "; ".join(f"{list(error.path)}: {error.message}" for error in errors[:4])
        )
    for collection in ("resources", "observed_resources"):
        resources = blueprint[collection]
        ids = [row["id"] for row in resources]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate resource IDs")
        for row in resources:
            if set(row["depends_on"]) - set(ids):
                raise ValueError("Dangling resource dependencies")
    blocked = bool(blueprint["conflicts"]) or any(
        row["blocking"] for row in blueprint["questions"]
    )
    blocked = blocked or (
        blueprint["constraints"].get("require_fixed_region") is True
        and blueprint["region"] is None
    )
    expected_ready = (
        blueprint["intent"] in {"create", "modify"}
        and bool(blueprint["resources"])
        and blueprint["output_format"] != "unspecified"
        and not blocked
    )
    if blueprint["ready"] != expected_ready:
        raise ValueError("Readiness does not match unresolved requirements")
    if conversation is not None:
        sources = {
            f"turn:{index}": row["content"]
            for index, row in enumerate(conversation)
            if row["role"] == "user"
        }
        sources.update(
            {"file:" + name: content for name, content in (files or {}).items()}
        )
        evidence = [
            *blueprint["evidence"],
            *[item for row in blueprint["conflicts"] for item in row["evidence"]],
        ]
        for item in evidence:
            if (
                item["source"] not in sources
                or item["quote"] not in sources[item["source"]]
            ):
                raise ValueError(
                    "Evidence must quote a visible user turn or attached source file"
                )
            if item in blueprint["evidence"]:
                try:
                    pointer_get(blueprint, item["path"])
                except (KeyError, IndexError, TypeError, ValueError) as error:
                    raise ValueError("Evidence points outside the blueprint") from error
        if not evidence:
            raise ValueError("Blueprint requires grounded evidence")
    return blueprint


class CfnLoader(yaml.SafeLoader):
    pass


CfnLoader.yaml_implicit_resolvers = {
    key: [entry for entry in entries if entry[0] != "tag:yaml.org,2002:timestamp"]
    for key, entries in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def read_hcl(code: str) -> dict:
    from hcl2.utils import SerializationOptions

    return hcl2.loads(
        code,
        serialization_options=SerializationOptions(
            strip_string_quotes=True,
            with_comments=False,
            explicit_blocks=False,
            preserve_heredocs=False,
        ),
    )


def cfn_intrinsic(loader, tag, node):
    if tag not in {
        "Ref",
        "GetAtt",
        "Sub",
        "Join",
        "Split",
        "Select",
        "If",
        "Equals",
        "And",
        "Or",
        "Not",
        "FindInMap",
        "GetAZs",
        "ImportValue",
        "Cidr",
        "Base64",
        "Transform",
        "Length",
        "ToJsonString",
    }:
        raise ValueError("Unsupported CloudFormation intrinsic: " + tag)
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node)
    else:
        value = loader.construct_mapping(node)
    return {tag if tag == "Ref" else "Fn::" + tag: value}


CfnLoader.add_multi_constructor("!", cfn_intrinsic)


def property_name(name: str) -> str:
    if name in ALIASES:
        return ALIASES[name]
    return (
        re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
        if any(char.isupper() for char in name)
        else name
    )


def normalize_value(
    value: Any, source_format: str, parameters: set[str], resource_ids: set[str]
):
    if isinstance(value, list):
        return [
            normalize_value(item, source_format, parameters, resource_ids)
            for item in value
        ]
    if isinstance(value, dict):
        if set(value) == {"Ref"}:
            target = value["Ref"]
            return (
                {"parameter": target}
                if target in parameters or target.startswith("AWS::")
                else {"resource": target, "attribute": "id"}
            )
        if set(value) == {"Fn::GetAtt"}:
            target = value["Fn::GetAtt"]
            parts = target.split(".") if isinstance(target, str) else target
            return {"resource": parts[0], "attribute": ".".join(parts[1:])}
        return {
            key: normalize_value(item, source_format, parameters, resource_ids)
            for key, item in value.items()
        }
    if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
        expression = value[2:-1]
        if re.fullmatch(r"var\.[A-Za-z_][A-Za-z_0-9]*", expression):
            return {"parameter": expression[4:]}
        if re.fullmatch(
            r"aws_[a-z_]+\.[A-Za-z_][A-Za-z_0-9]*\.[A-Za-z_][A-Za-z_0-9]*", expression
        ):
            native_type, name, attribute = expression.split(".")
            return {"resource": native_type + "." + name, "attribute": attribute}
        return {"expression": {"source_format": source_format, "text": expression}}
    if isinstance(value, str) and "${" in value:
        return {"expression": {"source_format": source_format, "text": value}}
    return value


def read_source(code: str, source_format: str) -> dict:
    """Parse source without executing modules, templates, provider calls or code."""
    if source_format == "terraform":
        parsed = read_hcl(code)
        native = [
            (kind, name, props)
            for block in parsed.get("resource", [])
            for kind, instances in block.items()
            for name, props in instances.items()
        ]
        parameters = {name for block in parsed.get("variable", []) for name in block}
        ids = {kind + "." + name for kind, name, _ in native}
    elif source_format == "cloudformation":
        parsed = yaml.load(code, Loader=CfnLoader)
        if not isinstance(parsed, dict) or not isinstance(
            parsed.get("Resources"), dict
        ):
            raise ValueError("CloudFormation source requires Resources")
        allowed_intrinsics = {
            "Fn::" + name
            for name in (
                "GetAtt",
                "Sub",
                "Join",
                "Split",
                "Select",
                "If",
                "Equals",
                "And",
                "Or",
                "Not",
                "FindInMap",
                "GetAZs",
                "ImportValue",
                "Cidr",
                "Base64",
                "Transform",
                "Length",
                "ToJsonString",
            )
        }

        def check_intrinsics(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if str(key).startswith("Fn::") and key not in allowed_intrinsics:
                        raise ValueError(
                            "Unsupported CloudFormation intrinsic: " + str(key)
                        )
                    check_intrinsics(child)
            elif isinstance(value, list):
                for child in value:
                    check_intrinsics(child)

        check_intrinsics(parsed)
        native = [
            (body["Type"], name, body.get("Properties", {}))
            for name, body in parsed["Resources"].items()
        ]
        parameters = set(parsed.get("Parameters", {}))
        ids = {name for _, name, _ in native}
    else:
        raise ValueError("Unsupported IaC format")
    if not native:
        raise ValueError("No managed AWS resources in source")
    resources = []
    for kind, name, props in native:
        if kind not in NATIVE_TYPES:
            raise ValueError("Unsupported resource type: " + kind)
        resource_id = kind + "." + name if source_format == "terraform" else name
        normalized = {
            property_name(key): normalize_value(value, source_format, parameters, ids)
            for key, value in props.items()
            if key not in {"__start_line__", "__end_line__"}
        }
        resources.append(
            {
                "id": resource_id,
                "type": NATIVE_TYPES[kind],
                "operation": "create",
                "properties": normalized,
                "depends_on": [],
            }
        )
    return {
        "resources": resources,
        "parameters": sorted(parameters),
        "source_format": source_format,
        "parsed": parsed,
    }


def code_fingerprint(code: str, source_format: str) -> str:
    """Exact parsed-program hash; not a claim of complete semantic deduplication."""
    if source_format == "terraform":
        return digest(read_hcl(code))
    return digest(yaml.load(code, Loader=CfnLoader))


def source_blueprint(source: dict, output_format: str) -> dict:
    result = empty_blueprint()
    result.update(
        intent="create",
        output_format=output_format,
        resources=deepcopy(source["resources"]),
        ready=True,
    )
    return result
