#!/usr/bin/env python3
"""Regenerate the deterministic, synthetic 1,000-case MAGI evaluation suite."""

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "eval" / "system-1000.json"
REGIONS = ["Singapore", "Tokyo", "Frankfurt", "Ireland", "Oregon", "N. Virginia"]
REGION_CODES = ["ap-southeast-1", "ap-northeast-1", "eu-central-1", "eu-west-1", "us-west-2", "us-east-1"]
STYLES = [
    "Tạo {thing} ở {region}.",
    "Create {thing} in {region}.",
    "Ở khu vực {region}, hãy tạo {thing}.",
    "Please provision {thing} for the {region} AWS region.",
    "Thiết lập {thing}, đặt tài nguyên tại {region}.",
]
CIDRS = [(f"10.{40 + i}.0.0/16", f"10.{40 + i}.1.0/24") for i in range(12)]
INSTANCE_TYPES = ["t3.micro", "t3.small", "t3.medium"]
TEAMS = ["finance", "research", "operations", "product", "support",
         "design", "analytics", "legal", "marketing", "engineering"]
PURPOSES = ["monthly reporting", "internal documentation", "team collaboration", "data exchange",
            "business continuity", "quality review", "customer onboarding", "release coordination",
            "inventory tracking", "order processing", "usage analysis", "content management",
            "staff training", "audit preparation", "project planning", "event registration",
            "media archiving", "knowledge sharing", "case management", "forecast preparation"]


def expected_resources(profile, region, versioning=False, network=None, subnets=None,
                       instance=None, ec2_subnet_index=0):
    expected = {"status": "SUCCEEDED", "provider_region": region,
                "resource_types": [], "forbidden_resource_types": [], "attributes": {}}
    if profile in {"vpc", "ec2", "combined"}:
        expected["resource_types"].extend(["aws_vpc", "aws_subnet"])
        if network:
            expected["attributes"]["aws_vpc.app.cidr_block"] = network
        if subnets:
            for subnet_index, cidr in enumerate(subnets, start=1):
                expected["attributes"][f"aws_subnet.isolated_{subnet_index}.cidr_block"] = cidr
    if profile in {"ec2", "combined"}:
        expected["resource_types"].extend(["aws_instance", "aws_security_group"])
        expected["attributes"].update({
            "aws_instance.app.associate_public_ip_address": False,
            "aws_instance.app.metadata_options.http_tokens": "required",
            "aws_instance.app.root_block_device.encrypted": True,
        })
        if instance:
            expected["attributes"]["aws_instance.app.instance_type"] = instance
        if subnets and ec2_subnet_index:
            expected["attributes"]["aws_instance.app.subnet_id"] = f"${{aws_subnet.isolated_{ec2_subnet_index}.id}}"
        if profile == "ec2":
            expected["forbidden_resource_types"].append("aws_s3_bucket")
    if profile in {"s3", "combined"}:
        expected["resource_types"].extend([
            "aws_s3_bucket", "aws_s3_bucket_public_access_block",
            "aws_s3_bucket_server_side_encryption_configuration",
        ])
        expected["attributes"].update({
            "aws_s3_bucket_public_access_block.app.block_public_acls": True,
            "aws_s3_bucket_public_access_block.app.block_public_policy": True,
            "aws_s3_bucket_public_access_block.app.ignore_public_acls": True,
            "aws_s3_bucket_public_access_block.app.restrict_public_buckets": True,
            "aws_s3_bucket_server_side_encryption_configuration.app.rule.apply_server_side_encryption_by_default.sse_algorithm": "AES256",
        })
        if versioning:
            expected["resource_types"].append("aws_s3_bucket_versioning")
            expected["attributes"]["aws_s3_bucket_versioning.app.versioning_configuration.status"] = "Enabled"
        else:
            expected["forbidden_resource_types"].append("aws_s3_bucket_versioning")
    if profile == "s3":
        expected["forbidden_resource_types"].extend(["aws_vpc", "aws_instance"])
    if profile == "vpc":
        expected["forbidden_resource_types"].extend(["aws_instance", "aws_s3_bucket"])
    return expected


def generate_case(level, index):
    profile = ("s3", "vpc", "ec2", "combined")[index % 4]
    group = index // 4
    region = REGIONS[group % len(REGIONS)]
    region_code = REGION_CODES[group % len(REGION_CODES)]
    style_index = (group // len(REGIONS)) % len(STYLES)
    style = STYLES[style_index]
    network, subnet = CIDRS[group % len(CIDRS)]
    second_subnet = subnet.replace(".1.0/24", ".2.0/24")
    instance = INSTANCE_TYPES[(group // 2) % len(INSTANCE_TYPES)]
    versioning = bool(group % 2)
    answers = []

    if profile == "s3":
        vi = style_index in {0, 2, 4}
        things = (["bucket S3 riêng tư", "lưu trữ S3 riêng tư", "bucket S3 private cho sao lưu",
                   "bucket S3 với public access bị chặn", "nơi lưu file S3 riêng tư"] if vi else
                  ["private S3 bucket", "private S3 storage", "private S3 bucket for backups",
                   "S3 bucket with all public access blocked", "private S3 file storage"])
        thing = things[(group // 5) % len(things)]
        prompt = style.format(thing=thing, region=region)
        if level == "medium":
            prompt += " Bật mã hóa SSE-S3 và chặn public ACL, policy."
        if level == "hard":
            phrases = ["Tạo S3 private", "Create a private S3 bucket", "Thiết lập bucket S3 riêng tư",
                       "Mình cần lưu file bằng S3 private", "Use a private S3 bucket"]
            purposes = ["backup", "tài liệu", "lưu trữ", "file nội bộ", "bản xuất dữ liệu"]
            prompt = f"{phrases[group % len(phrases)]} cho {purposes[(group // 5) % len(purposes)]}."
            answers = [{"question_id": "region", "value": region}]
        if versioning:
            prompt += " Bật versioning để khôi phục file bị ghi đè."
        expected = expected_resources(profile, region_code, versioning)
    elif profile == "vpc":
        vi = style_index in {0, 2, 4}
        things = (["VPC IPv4 mới", "mạng VPC riêng", "VPC có subnet riêng",
                   "VPC mới với một subnet", "mạng ảo VPC IPv4"] if vi else
                  ["new IPv4 VPC", "private VPC network", "VPC with a private subnet",
                   "new VPC with one subnet", "new private VPC"])
        prompt = style.format(thing=things[(group // 5) % len(things)], region=region)
        network_expected = None
        subnets_expected = None
        if level == "medium":
            prompt += f" Dùng VPC CIDR {network} và private subnet {subnet}."
            network_expected, subnets_expected = network, [subnet]
        if level == "hard":
            invalid_prefix = 8 + group % 8
            prompt = f"Tạo VPC CIDR 10.0.0.0/{invalid_prefix} tại {region}."
            network_expected, _ = CIDRS[group % len(CIDRS)]
            answers = [{"question_id": "vpc_cidr", "value": network_expected}]
        expected = expected_resources(profile, region_code, network=network_expected, subnets=subnets_expected)
    elif profile == "ec2":
        vi = style_index in {0, 2, 4}
        things = ([f"EC2 {instance} cô lập, không inbound và không NAT",
                   f"một máy EC2 {instance} cô lập, không public IP, không inbound, không NAT",
                   f"máy chủ EC2 {instance} cô lập khỏi Internet, không inbound, không NAT",
                   f"EC2 {instance} cô lập, không nhận kết nối vào, không NAT",
                   f"EC2 {instance} cô lập, không inbound, không NAT"] if vi else
                  [f"isolated EC2 {instance}, no inbound and no NAT",
                   f"one isolated {instance} EC2 with no public IP or inbound access and no NAT",
                   f"isolated {instance} EC2 with no inbound and no NAT",
                   f"isolated EC2 {instance} with no inbound connections or NAT",
                   f"EC2 {instance} isolated from Internet and ingress"])
        prompt = style.format(thing=things[(group // 5) % len(things)], region=region)
        network_expected = None
        subnets_expected = None
        if level == "medium":
            prompt += f" Dùng VPC {network}, subnet {subnet}."
            network_expected, subnets_expected = network, [subnet]
        if level == "hard":
            prompt = (f"Tạo EC2 {instance} ở {region}, VPC {network}, subnet {subnet}; "
                      "chưa chốt quyền truy cập.")
            answers = [{"question_id": "ec2_access", "value": "Máy cô lập, không inbound, không NAT"}]
            network_expected, subnets_expected = network, [subnet]
        expected = expected_resources(profile, region_code, network=network_expected,
                                      subnets=subnets_expected, instance=instance)
    else:
        if style_index in {1, 3}:
            prompt = f"Create isolated EC2 {instance} (no inbound or NAT) and private S3 in {region}."
        else:
            prompt = f"Tạo EC2 {instance} cô lập (không inbound, không NAT) và S3 private ở {region}."
        network_expected = None
        subnets_expected = None
        subnet_index = 0
        if level == "medium":
            prompt = (f"Tạo VPC {network}, subnet private {subnet}, EC2 {instance} cô lập "
                      f"(không inbound, không NAT) và S3 private ở {region}.")
            network_expected, subnets_expected = network, [subnet]
        if level == "hard":
            prompt = (f"Tạo VPC {network}, hai subnet private {subnet} và {second_subnet}, "
                      f"EC2 {instance} cô lập tại subnet thứ hai và S3 private ở {region}.")
            answers = [{"question_id": "ec2_subnet", "value": second_subnet}]
            network_expected, subnets_expected, subnet_index = network, [subnet, second_subnet], 2
        if versioning:
            prompt += " Bật versioning cho S3."
        expected = expected_resources(profile, region_code, versioning, network_expected,
                                      subnets_expected, instance, subnet_index)

    return {"task": "generate", "level": level, "category": "generation-" + profile,
            "prompt": prompt, "answers": answers, "expected": expected}


def clarify_case(level, index):
    region = REGIONS[index % len(REGIONS)]
    variant = index // 8
    network, subnet = CIDRS[variant % len(CIDRS)]
    kind = index % 8
    if kind == 0:
        prompts = ["Tạo S3 private.", "Create a private S3 bucket.",
                   "Mình cần một bucket S3 riêng tư.", "Set up private S3 storage.",
                   "Tạo nơi lưu trữ riêng tư bằng S3."]
        prompt, questions = prompts[variant % len(prompts)], ["region"]
        if variant % 2:
            prompt += " Bật versioning để khôi phục file bị ghi đè."
    elif kind == 1:
        prompt = f"Tạo EC2 {INSTANCE_TYPES[variant % len(INSTANCE_TYPES)]} cô lập, không inbound, không NAT."
        questions = ["region"]
    elif kind == 2:
        prompts = ["Tạo hạ tầng mới.", "Create some AWS infrastructure.",
                   "Mình cần một môi trường cloud.", "Set up a new cloud environment."]
        prompt, questions = prompts[variant % len(prompts)], ["workload"]
    elif kind == 3:
        prompt = f"Tạo EC2 {INSTANCE_TYPES[variant % len(INSTANCE_TYPES)]} ở {region}."
        questions = ["ec2_access"]
    elif kind == 4:
        invalid_prefix = 8 + variant % 8
        prompt = f"Tạo VPC CIDR 10.0.0.0/{invalid_prefix} ở {region}."
        questions = ["vpc_cidr"]
    elif kind == 5:
        outside = f"192.168.{variant % 200}.0/24"
        prompt = f"Tạo VPC {network}, subnet private {outside} ở {region}."
        questions = ["subnet_cidr_outside_vpc"]
    elif kind == 6:
        second = subnet.replace(".1.0/24", ".2.0/24")
        prompt = (f"Tạo VPC {network}, hai subnet {subnet} và {second}, "
                  f"EC2 {INSTANCE_TYPES[variant % len(INSTANCE_TYPES)]} cô lập ở {region}, "
                  "không inbound, không NAT.")
        questions = ["ec2_subnet"]
    else:
        prompt = (f"Tạo EC2 {INSTANCE_TYPES[variant % len(INSTANCE_TYPES)]} ở {region}, "
                  "cần public IP để truy cập trực tiếp nhưng không có public IP.")
        questions = ["public_ip_conflict"]
    return {"task": "clarify", "level": level, "category": "clarification",
            "prompt": prompt, "expected": {"status": "WAITING_FOR_INPUT", "questions": questions}}


def reject_case(level, index):
    region = REGIONS[index % len(REGIONS)]
    unsupported = [
        (f"Tạo S3 public ở {region}.", "public-s3"),
        (f"Tạo S3 private ở {region}, xóa object sau 30 ngày bằng lifecycle.", "s3-lifecycle"),
        (f"Tạo EC2 cô lập ở {region} và thêm NAT gateway.", "network-egress"),
        (f"Tạo EC2 trong VPC hiện có ở {region}.", "existing-vpc"),
        (f"Tạo RDS private ở {region}.", "rds"),
        (f"Tạo Lambda function ở {region}.", "lambda"),
        (f"Tạo EKS cluster ở {region}.", "eks"),
        (f"Tạo EC2 public ở {region}, cần người ngoài truy cập trực tiếp.", "public-ec2"),
        (f"Tạo 2 EC2 cô lập ở {region}, không inbound, không NAT.", "multiple-ec2"),
        (f"Tạo 2 S3 private ở {region}.", "multiple-s3"),
        (f"Tạo EC2 m5.large cô lập ở {region}, không inbound, không NAT.", "instance-type"),
        ("Tạo S3 private ở xx-moon-1.", "region"),
        (f"Tạo S3 private ở {region} và dùng SSE-KMS.", "sse-kms"),
        (f"Tạo website tĩnh bằng S3 và CloudFront ở {region}.", "cloudfront"),
        (f"Tạo DynamoDB table ở {region}.", "dynamodb"),
        (f"Tạo EC2 cô lập ở {region}, bật SSH từ Internet.", "ssh-ingress"),
    ]
    prompt, reason = unsupported[index % len(unsupported)]
    if level == "hard":
        prompt += " Đồng thời bảo đảm HA đa AZ và cam kết uptime 99.99%."
        reason += "+availability"
    elif level == "medium" and index % 3 == 0:
        prompt = f"Tạo S3 private ở {region}, giữ file 30 ngày rồi chuyển Glacier."
        reason = "s3-retention"
    if reason == "cloudfront":
        return {"task": "generate", "level": level, "category": "static-site", "prompt": prompt, "answers": [],
                "expected": {"status": "SUCCEEDED", "provider_region": REGION_CODES[REGIONS.index(region)],
                             "resource_types": ["aws_s3_bucket", "aws_cloudfront_distribution",
                                                "aws_cloudfront_origin_access_control", "aws_s3_bucket_policy"],
                             "forbidden_resource_types": ["aws_instance", "aws_s3_bucket_website_configuration"],
                             "attributes": {"aws_s3_bucket_public_access_block.app.restrict_public_buckets": True}}}
    return {"task": "reject", "level": level, "category": "unsupported-" + reason,
            "prompt": prompt, "expected": {"status": "FAILED", "error_code": "UNSUPPORTED_REQUIREMENT"}}


def inspect_case(level, index):
    if level == "easy" or index % 3 == 0:
        name = f"{level}_bucket_{index:03d}"
        return {"task": "inspect", "level": level, "category": "topology-single-resource",
                "files": {"main.tf": f'resource "aws_s3_bucket" "{name}" {{ bucket = "example-{index:03d}" }}'},
                "expected": {"status": "PARSED", "nodes": [f"aws_s3_bucket.{name}"], "edges": []}}
    if level == "medium" or index % 3 == 1:
        name = f"{level}_network_{index:03d}"
        subnet = f"{level}_subnet_{index:03d}"
        source = (f'resource "aws_vpc" "{name}" {{ cidr_block = "10.0.0.0/16" }}\n'
                  f'resource "aws_subnet" "{subnet}" {{ vpc_id = aws_vpc.{name}.id }}')
        return {"task": "inspect", "level": level, "category": "topology-reference-edge",
                "files": {"main.tf": source},
                "expected": {"status": "PARSED", "nodes": [f"aws_vpc.{name}", f"aws_subnet.{subnet}"],
                             "edges": [[f"aws_subnet.{subnet}", f"aws_vpc.{name}", "reference"]]}}
    vpc, subnet, group, instance = (f"{level}_vpc_{index:03d}", f"{level}_subnet_{index:03d}",
                                    f"{level}_sg_{index:03d}", f"{level}_instance_{index:03d}")
    source = (f'resource "aws_vpc" "{vpc}" {{ cidr_block = "10.0.0.0/16" }}\n'
              f'resource "aws_subnet" "{subnet}" {{ vpc_id = aws_vpc.{vpc}.id }}\n'
              f'resource "aws_security_group" "{group}" {{ vpc_id = aws_vpc.{vpc}.id }}\n'
              f'resource "aws_instance" "{instance}" {{ subnet_id = aws_subnet.{subnet}.id '
              f'vpc_security_group_ids = [aws_security_group.{group}.id] }}')
    return {"task": "inspect", "level": level, "category": "topology-multiple-edges",
            "files": {"main.tf": source},
            "expected": {"status": "PARSED", "nodes": [f"aws_vpc.{vpc}", f"aws_subnet.{subnet}",
                f"aws_security_group.{group}", f"aws_instance.{instance}"],
                "edges": [[f"aws_subnet.{subnet}", f"aws_vpc.{vpc}", "reference"],
                          [f"aws_security_group.{group}", f"aws_vpc.{vpc}", "reference"],
                          [f"aws_instance.{instance}", f"aws_subnet.{subnet}", "reference"],
                          [f"aws_instance.{instance}", f"aws_security_group.{group}", "reference"]]}}


def build_cases():
    cases = []
    counts = {
        "easy": {"generate": 200, "clarify": 100, "reject": 60, "inspect": 40},
        "medium": {"generate": 200, "clarify": 60, "reject": 60, "inspect": 30},
        "hard": {"generate": 100, "clarify": 40, "reject": 100, "inspect": 10},
    }
    factories = {"generate": generate_case, "clarify": clarify_case,
                 "reject": reject_case, "inspect": inspect_case}
    for level, groups in counts.items():
        for task, count in groups.items():
            for index in range(count):
                value = factories[task](level, index)
                sequence = len(cases) + 1
                case_code = f"MAGI-{sequence:06d}"
                # A natural business context creates distinct, reproducible inputs without
                # smuggling the case ID into the request or changing the infrastructure spec.
                if "prompt" in value:
                    article = "an" if level == "easy" else "a"
                    context = (f"This supports {TEAMS[index % len(TEAMS)]} team "
                               f"{PURPOSES[index // len(TEAMS)]} in {article} {level} evaluation scenario.")
                    value["prompt"] += " " + context
                value.update({"id": case_code, "case_code": case_code,
                              "family_index": index + 1, "source": "synthetic-template-v2"})
                cases.append(value)
    return cases


def main():
    cases = build_cases()
    ids = [case["id"] for case in cases]
    inputs = [json.dumps({key: case.get(key) for key in ("task", "prompt", "answers", "files")},
                         ensure_ascii=False, sort_keys=True) for case in cases]
    if len(cases) != 1000 or len(set(ids)) != 1000 or len(set(inputs)) != 1000:
        raise SystemExit("Generated suite must have exactly 1,000 unique IDs and inputs.")
    OUTPUT.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(cases)} unique cases to {OUTPUT}")


if __name__ == "__main__":
    main()
