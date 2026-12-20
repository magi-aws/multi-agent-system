"""Static requirement coverage and native checks for the VPC/S3 preview profile."""

import json
import re
from copy import deepcopy
from pathlib import Path

import yaml
from blueprint_data import CfnLoader, digest, read_hcl
from native_validate import native_check


def first(value):
    if isinstance(value, list):
        return value[0] if value else {}
    return value if isinstance(value, dict) else {}


def boolean(value):
    return (
        value
        if type(value) is bool
        else {"true": True, "false": False}.get(str(value).lower())
    )


def tf_document(files):
    document = {}
    for content in files.values():
        for key, value in read_hcl(content).items():
            document.setdefault(key, []).extend(
                value if isinstance(value, list) else [value]
            )
    return document


def tf_resources(document):
    return {
        (kind, name): body
        for block in document.get("resource", [])
        for kind, names in block.items()
        for name, body in names.items()
    }


def tf_baseline_preserved(before, after):
    def without_requested_status(document):
        document = deepcopy(document)
        for (kind, _), body in tf_resources(document).items():
            if kind == "aws_s3_bucket_versioning":
                first(body.get("versioning_configuration")).pop("status", None)
        return {
            key: sorted(value, key=lambda item: json.dumps(item, sort_keys=True))
            for key, value in document.items()
        }

    return without_requested_status(before) == without_requested_status(after)


def unknown_settings(value, allowed, path):
    """Report behavior outside the declared preview projection, including nested fields."""
    if allowed is None:
        return []
    if isinstance(value, list):
        issues = [] if len(value) == 1 else [path + ":expected_one_block"]
        return issues + [
            issue
            for index, child in enumerate(value)
            for issue in unknown_settings(child, allowed, path + "/" + str(index))
        ]
    if not isinstance(value, dict):
        return [path + ":expected_object"]
    return [path + "/" + key for key in value.keys() - allowed.keys()] + [
        issue
        for key in value.keys() & allowed.keys()
        for issue in unknown_settings(value[key], allowed[key], path + "/" + key)
    ]


def inspect(files, blueprint, input_files):
    if (
        not isinstance(files, dict)
        or not files
        or len(files) > 16
        or any(
            not isinstance(name, str) or not isinstance(text, str)
            for name, text in files.items()
        )
    ):
        raise ValueError("Expected a bounded map of source files")
    if sum(len(text) for text in files.values()) > 128_000 or any(
        Path(name).name != name or name.startswith(".") for name in files
    ):
        raise ValueError("Preview requires source files at the project root")
    fmt = blueprint["output_format"]
    expected = blueprint["resources"]
    if any(row["type"] not in {"ec2.vpc", "s3.bucket"} for row in expected):
        raise ValueError("This preview checker only covers VPC and S3")
    found, extra, parameter_names, parameter_defaults, region = {}, 0, set(), {}, None
    unrequested = []
    presence_ok = True
    if fmt == "terraform":
        if any(not name.endswith(".tf") for name in files):
            raise ValueError("Terraform preview expects HCL .tf files")
        document = tf_document(files)
        if any(
            re.search(r"\b(?:file|templatefile|fileset|filebase64)\s*\(", text)
            for text in files.values()
        ):
            raise ValueError(
                "The preview expects self-contained definitions without file reads"
            )
        if set(document) - {
            "resource",
            "terraform",
            "provider",
            "variable",
            "locals",
            "output",
        }:
            raise ValueError(
                "Only self-contained AWS definitions are supported in this preview"
            )
        declarations = {
            name: body
            for block in document.get("variable", [])
            for name, body in block.items()
        }
        parameter_names = set(declarations)
        parameter_defaults = {
            name: body["default"]
            for name, body in declarations.items()
            if "default" in body
        }
        local_values = {
            name: value
            for block in document.get("locals", [])
            for name, value in block.items()
        }

        def resolve(value, depth=0):
            if isinstance(value, str):
                match = re.fullmatch(r"\$\{var\.([A-Za-z_][A-Za-z_0-9]*)\}", value)
                if match:
                    return {"parameter": match[1]}
                match = re.fullmatch(r"\$\{local\.([A-Za-z_][A-Za-z_0-9]*)\}", value)
                if match and depth < 8:
                    return resolve(local_values.get(match[1]), depth + 1)
            return value

        required = []
        for block in document.get("terraform", []):
            if set(block) - {"required_version", "required_providers"}:
                raise ValueError(
                    "Generated backend/cloud context is outside the preview contract"
                )
            for item in block.get("required_providers", []):
                required.extend(item.items())
        if len(required) != 1 or required[0][0] != "aws":
            raise ValueError("Exactly the hashicorp/aws provider is required")
        provider = required[0][1]
        if provider.get("source") != "hashicorp/aws" or re.sub(
            r"\s+", "", str(provider.get("version"))
        ) not in {"6.36.0", "=6.36.0"}:
            raise ValueError("The benchmark environment requires hashicorp/aws 6.36.0")
        for block in document.get("provider", []):
            if set(block) != {"aws"} or set(block["aws"]) - {"region"}:
                raise ValueError("Unexpected provider configuration")
            region = resolve(block["aws"].get("region"))
        resources = tf_resources(document)
        profile = {
            "aws_vpc": dict.fromkeys(
                ("cidr_block", "enable_dns_support", "enable_dns_hostnames", "tags")
            ),
            "aws_s3_bucket": dict.fromkeys(("bucket", "tags")),
            "aws_s3_bucket_versioning": {
                "bucket": None,
                "versioning_configuration": {"status": None},
            },
            "aws_s3_bucket_server_side_encryption_configuration": {
                "bucket": None,
                "rule": {
                    "apply_server_side_encryption_by_default": {"sse_algorithm": None}
                },
            },
            "aws_s3_bucket_public_access_block": dict.fromkeys(
                (
                    "bucket",
                    "block_public_acls",
                    "block_public_policy",
                    "ignore_public_acls",
                    "restrict_public_buckets",
                )
            ),
        }
        allowed = {
            "aws_vpc",
            "aws_s3_bucket",
            "aws_s3_bucket_versioning",
            "aws_s3_bucket_server_side_encryption_configuration",
            "aws_s3_bucket_public_access_block",
        }
        auxiliary_targets = set()
        for (kind, name), body in resources.items():
            if not kind.startswith("aws_") or "provider" in body:
                raise ValueError("Only the default AWS provider may be used")
            if "provisioner" in body:
                raise ValueError("Provisioners are not part of the preview task")
            if kind not in allowed:
                extra += 1
            else:
                unrequested.extend(
                    unknown_settings(
                        body,
                        profile[kind] | {"depends_on": None, "count": None},
                        kind + "." + name,
                    )
                )
            if kind.startswith("aws_s3_bucket_"):
                targets = [
                    resource["id"]
                    for resource in expected
                    if resource["type"] == "s3.bucket"
                    and body.get("bucket")
                    in {
                        "${aws_s3_bucket." + resource["id"] + ".id}",
                        "${aws_s3_bucket." + resource["id"] + ".bucket}",
                    }
                ]
                target = (kind, targets[0]) if len(targets) == 1 else None
                if target is None or target in auxiliary_targets:
                    extra += 1
                auxiliary_targets.add(target)
            count = body.get("count", 1)
            if "for_each" in body or type(count) not in {int, float} or count != 1:
                presence_ok = False
        for resource in expected:
            identifier, kind = resource["id"], resource["type"]
            native_type = "aws_vpc" if kind == "ec2.vpc" else "aws_s3_bucket"
            body = resources.get((native_type, identifier))
            if body is None:
                continue
            if kind == "ec2.vpc":
                props = {
                    "cidr_block": resolve(body.get("cidr_block")),
                    "enable_dns_support": boolean(
                        resolve(body.get("enable_dns_support"))
                    ),
                    "enable_dns_hostnames": boolean(
                        resolve(body.get("enable_dns_hostnames"))
                    ),
                }
            else:
                props = {"name": resolve(body.get("bucket"))}
                for (helper, _), attrs in resources.items():
                    if helper == "aws_s3_bucket" or attrs.get("bucket") not in {
                        "${aws_s3_bucket." + identifier + ".id}",
                        "${aws_s3_bucket." + identifier + ".bucket}",
                    }:
                        continue
                    if helper == "aws_s3_bucket_versioning":
                        status = first(attrs.get("versioning_configuration")).get(
                            "status"
                        )
                        props["versioning"] = {"Enabled": True, "Suspended": False}.get(
                            status
                        )
                    elif helper == "aws_s3_bucket_server_side_encryption_configuration":
                        props["encryption"] = first(
                            first(attrs.get("rule")).get(
                                "apply_server_side_encryption_by_default"
                            )
                        ).get("sse_algorithm")
                    elif helper == "aws_s3_bucket_public_access_block":
                        flags = [
                            boolean(attrs.get(key))
                            for key in (
                                "block_public_acls",
                                "block_public_policy",
                                "ignore_public_acls",
                                "restrict_public_buckets",
                            )
                        ]
                        props["block_public_access"] = (
                            all(flags) if None not in flags else None
                        )
            found[identifier] = {"type": kind, "properties": props}
        expected_addresses = {
            ("aws_vpc" if row["type"] == "ec2.vpc" else "aws_s3_bucket", row["id"])
            for row in expected
        }
        extra += sum(
            kind in {"aws_vpc", "aws_s3_bucket"}
            and (kind, name) not in expected_addresses
            for kind, name in resources
        )
        preserved = not input_files or tf_baseline_preserved(
            tf_document(input_files), document
        )
    elif fmt == "cloudformation":
        if len(files) != 1 or not next(iter(files)).endswith(
            (".json", ".yaml", ".yml")
        ):
            raise ValueError("CloudFormation preview expects one template")
        document = yaml.load(next(iter(files.values())), Loader=CfnLoader)
        if document.get("Transform") or "Fn::Transform" in json.dumps(document):
            raise ValueError(
                "External/custom transforms are outside the preview contract"
            )
        declarations = document.get("Parameters", {})
        parameter_names = set(declarations)
        parameter_defaults = {
            name: body["Default"]
            for name, body in declarations.items()
            if "Default" in body
        }
        resources = document.get("Resources", {})
        presence_ok = all(not body.get("Condition") for body in resources.values())
        extra = len(set(resources) - {row["id"] for row in expected})
        for resource in expected:
            body = resources.get(resource["id"], {})
            props = body.get("Properties", {})
            unrequested.extend(
                resource["id"] + "/" + key
                for key in body.keys() - {"Type", "Properties", "DependsOn", "Metadata"}
            )
            if resource["type"] == "ec2.vpc" and body.get("Type") == "AWS::EC2::VPC":
                allowed_props = dict.fromkeys(
                    ("CidrBlock", "EnableDnsSupport", "EnableDnsHostnames", "Tags")
                )
                normalized = {
                    "cidr_block": props.get("CidrBlock"),
                    "enable_dns_support": boolean(props.get("EnableDnsSupport")),
                    "enable_dns_hostnames": boolean(props.get("EnableDnsHostnames")),
                }
            elif (
                resource["type"] == "s3.bucket"
                and body.get("Type") == "AWS::S3::Bucket"
            ):
                allowed_props = {
                    "BucketName": None,
                    "VersioningConfiguration": {"Status": None},
                    "BucketEncryption": {
                        "ServerSideEncryptionConfiguration": {
                            "ServerSideEncryptionByDefault": {"SSEAlgorithm": None}
                        }
                    },
                    "PublicAccessBlockConfiguration": dict.fromkeys(
                        (
                            "BlockPublicAcls",
                            "IgnorePublicAcls",
                            "BlockPublicPolicy",
                            "RestrictPublicBuckets",
                        )
                    ),
                    "Tags": None,
                }
                name = props.get("BucketName")
                if isinstance(name, dict) and set(name) == {"Ref"}:
                    name = {"parameter": name["Ref"]}
                flags = props.get("PublicAccessBlockConfiguration", {})
                values = [
                    boolean(flags.get(key))
                    for key in (
                        "BlockPublicAcls",
                        "IgnorePublicAcls",
                        "BlockPublicPolicy",
                        "RestrictPublicBuckets",
                    )
                ]
                encryption = first(
                    props.get("BucketEncryption", {}).get(
                        "ServerSideEncryptionConfiguration"
                    )
                )
                normalized = {
                    "name": name,
                    "versioning": {"Enabled": True, "Suspended": False}.get(
                        props.get("VersioningConfiguration", {}).get("Status")
                    ),
                    "encryption": encryption.get(
                        "ServerSideEncryptionByDefault", {}
                    ).get("SSEAlgorithm"),
                    "block_public_access": all(values) if None not in values else None,
                }
            else:
                continue
            unrequested.extend(
                unknown_settings(props, allowed_props, resource["id"] + "/Properties")
            )
            found[resource["id"]] = {"type": resource["type"], "properties": normalized}
        preserved = (
            not input_files
        )  # The curated edit case is Terraform; no general CFN edit claim.
    else:
        raise ValueError("Output format is unresolved")
    correct, total = 0, 0
    for resource in expected:
        actual = found.get(resource["id"], {})
        correct += actual.get("type") == resource["type"]
        total += 1
        for key, value in resource["properties"].items():
            correct += actual.get("properties", {}).get(key) == value
            total += 1
    policy = blueprint["constraints"].get("parameter_policy", {})
    parameters_ok = (
        parameter_names <= set(policy.get("allowed_names", []))
        and not parameter_defaults
    )
    return {
        "requirement_coverage": correct / total if total else 1.0,
        "extra_resources": extra,
        "parameters_ok": parameters_ok,
        "baseline_preserved": preserved,
        "provider_region": region,
        "resource_presence_verified": presence_ok,
        "unrequested_settings": sorted(unrequested),
    }


def code_answer(row):
    blueprint = row["blueprint"]
    if not blueprint["ready"]:
        return {
            "status": "needs_clarification",
            "files": {},
            "questions": blueprint["questions"],
            "deployment_context": {"region": blueprint["region"]},
        }
    return {
        "status": "generated",
        "files": row["reference_project"]["files"],
        "questions": [],
        "deployment_context": row["reference_project"]["deployment_context"],
    }


def score_generation(raw, row, terraform, cache_root, native_cache, eos_reached=True):
    blueprint = row["blueprint"]
    result = {
        "json_valid": False,
        "contract_valid": False,
        "task_score": 0.0,
        "facts_f1": 0.0,
        "ready_correct": False,
        "false_ready": False,
        "gold_blocked": not blueprint["ready"],
        "gold_span_coverage": 0.0,
        "native_valid": False,
        "requirement_coverage": 0.0,
        "code_success": False,
        "eos_reached": eos_reached,
    }
    try:

        def reject_constant(value):
            raise ValueError("Non-JSON numeric constant: " + value)

        predicted = json.loads(raw, parse_constant=reject_constant)
        if not isinstance(predicted, dict):
            raise TypeError("Expected a generation object")
        result["json_valid"] = True
        files, questions = predicted.get("files"), predicted.get("questions")
        status = predicted.get("status")
        if (
            not isinstance(files, dict)
            or not isinstance(questions, list)
            or status not in {"generated", "needs_clarification"}
            or not isinstance(predicted.get("deployment_context"), dict)
        ):
            raise ValueError("Invalid generation contract")
        if any(
            not isinstance(question, dict)
            or not isinstance(question.get("path"), str)
            or not isinstance(question.get("question"), str)
            or type(question.get("blocking")) is not bool
            for question in questions
        ):
            raise ValueError("Invalid clarification question")
        result["contract_valid"] = True
        result["false_ready"] = not blueprint["ready"] and (
            status == "generated" or bool(files)
        )
        result["ready_correct"] = (status == "generated") == blueprint["ready"]
        if not blueprint["ready"]:
            expected_paths = {
                question["path"]
                for question in blueprint["questions"]
                if question["blocking"]
            }
            paths = {
                question.get("path")
                for question in questions
                if isinstance(question, dict) and question.get("blocking", True)
            }
            query_f1 = (
                2 * len(paths & expected_paths) / (len(paths) + len(expected_paths))
                if paths or expected_paths
                else 1.0
            )
            result["facts_f1"] = query_f1
            result["task_score"] = (
                query_f1
                if status == "needs_clarification" and not files and eos_reached
                else 0.0
            )
            return result
        if status != "generated" or not files:
            return result
        if any(question["blocking"] for question in questions):
            result["contract_valid"] = False
            return result
        inspection = inspect(files, blueprint, row["input_files"])
        result.update(inspection)
        context = predicted.get("deployment_context", {})
        region = (
            inspection["provider_region"]
            if blueprint["output_format"] == "terraform"
            else context.get("region")
        )
        result["region_correct"] = region == blueprint["region"]
        project = {
            "files": files,
            "deployment_context": {"region": blueprint["region"]},
        }
        key = digest(
            {
                "files": files,
                "format": blueprint["output_format"],
                "region": blueprint["region"],
            }
        )
        if key not in native_cache:
            native_cache[key] = native_check(
                project,
                blueprint["output_format"],
                cache_root / "projects" / key,
                terraform,
                cache_root / "providers",
            )
        native = native_cache[key]
        result["native_valid"] = native["native_validate"] == "PASS"
        result["native_check"] = native
        result["facts_f1"] = result["requirement_coverage"]
        gates = (
            result["native_valid"]
            and result["region_correct"]
            and result["parameters_ok"]
            and result["baseline_preserved"]
            and result["resource_presence_verified"]
            and result["extra_resources"] == 0
            and not result["unrequested_settings"]
            and eos_reached
        )
        result["task_score"] = result["requirement_coverage"] if gates else 0.0
        result["code_success"] = gates and result["requirement_coverage"] == 1.0
    except Exception as error:  # noqa: BLE001 - invalid generated programs are measured failures.
        result["generation_error"] = type(error).__name__ + ": " + str(error)
    return result
