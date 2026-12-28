"""Curate unchanged IaCGen prompts with a declared, manually reviewed field scope."""

import hashlib
import json
import shutil
from pathlib import Path

from iac_agent.requirements.contract import empty_spec, validate_spec

ROOT = Path(__file__).resolve().parents[1]
SCOPE = [
    "services.*",
    "region",
    "compute.instance_type",
    "compute.count",
    "networking.vpc_cidr",
    "networking.subnet_cidrs",
    "storage.versioning",
    "storage.database_engine",
    "security.public_access",
    "security.ssh",
    "security.tls",
    "ha_dr.multi_az",
    "ha_dr.availability_percent",
    "ha_dr.rpo_minutes",
    "ha_dr.rto_minutes",
    "budget.maximum_monthly_usd",
    "budget.hard_limit",
    "constraints.output_format",
]
# Required primary/use services, not every helper resource in the reference template.
SERVICES = {
    0: [("sqs", "SQS")],
    1: [("sns", "SNS")],
    2: [("s3", "S3")],
    4: [("ec2", "EC2")],
    5: [("dynamodb", "DynamoDB")],
    11: [("dynamodb", "DynamoDB")],
    3: [("s3", "S3")],
    6: [("ec2", "EC2")],
    8: [("cloudwatch", "CloudWatch Dashboard")],
    10: [("ec2", "EC2"), ("ssm", "SSM Parameter Store"), ("vpc", "default vpc/subnet")],
    13: [("ec2", "EC2")],
    16: [("glue", "AWS Glue"), ("s3", "S3")],
    7: [("ec2", "EC2"), ("ssm", "AWS Systems Manager")],
    9: [("efs", "One Zone file system")],
    12: [("ec2", "EC2"), ("vpc", "default vpc/subnet")],
    15: [("apigateway", "API Gateway"), ("lambda", "lambda")],
    17: [("cloudwatch", "CloudWatch"), ("sns", "SNS")],
    18: [("dynamodb", "DynamoDB"), ("eventbridge", "Amazon EventBridge")],
    14: [("ec2", "Elastic Network Interface")],
    34: [("rds", "RDS"), ("vpc", "VPC")],
    62: [("rds", "Amazon Aurora MySQL")],
    63: [("rds", "Amazon Aurora MySQL"), ("cloudwatch", "CloudWatch")],
    76: [("iam", "IAM roles")],
    94: [
        ("ec2", "EC2"),
        ("ssm", "AWS Systems Manager"),
        ("iam", "IAM role"),
        ("s3", "S3"),
        ("cloudwatch", "CloudWatch"),
    ],
    20: [("cloudwatch", "CloudWatch Dashboard")],
    24: [
        ("vpc", "VPC"),
        ("autoscaling", "auto scaling group"),
        ("ec2", "instances with Internet access"),
        ("elasticache", "ElastiCache"),
        ("lambda", "Lambda"),
        ("iam", "IAM role"),
    ],
    30: [
        ("efs", "EFS"),
        ("ec2", "EC2"),
        ("iam", "IAM roles"),
        ("ssm", "SSM"),
        ("cloudwatch", "CloudWatch"),
        ("vpc", "VPC"),
    ],
    31: [
        ("codedeploy", "AWS CodeDeploy"),
        ("ec2", "EC2"),
        ("autoscaling", "Auto Scaling"),
        ("alb", "Application Load Balancer"),
        ("rds", "RDS"),
        ("ssm", "AWS Systems Manager"),
        ("s3", "S3"),
    ],
    35: [("rds", "RDS"), ("vpc", "VPC")],
    37: [("s3", "secure bucket")],
}
EXTRA = {
    9: [("region", "us-east-1", "us-east-1a")],
    7: [("compute.instance_type", "t3.micro", "t3.micro")],
    10: [("security.ssh", True, "SSH key pair")],
    12: [("security.ssh", True, "SSH access controls")],
    34: [
        ("compute.instance_type", "db.r5.large", "db.r5.large"),
        ("storage.database_engine", "mysql", "MySQL"),
    ],
    62: [
        ("compute.instance_type", "db.t3.large", "db.t3.large"),
        ("compute.count", 2, "two database instances"),
        ("storage.database_engine", "mysql", "MySQL"),
        ("security.public_access", True, "publicly accessible"),
    ],
    63: [
        ("compute.instance_type", "db.t3.large", "db.t3.large"),
        ("compute.count", 2, "two publicly accessible instances"),
        ("storage.database_engine", "mysql", "MySQL"),
        ("security.public_access", True, "publicly accessible"),
        ("ha_dr.multi_az", True, "multi-AZ Aurora cluster"),
    ],
    24: [("compute.instance_type", "cache.m3.medium", "cache.m3.medium")],
    30: [
        ("compute.count", 2, "two EC2 instances"),
        ("ha_dr.multi_az", True, "multi-AZ accessibility"),
    ],
    31: [("storage.database_engine", "mysql", "MySQL")],
    35: [
        ("compute.instance_type", "db.t3.micro", "db.t3.micro"),
        ("storage.database_engine", "mysql", "MySQL"),
    ],
    37: [
        ("security.public_access", False, "Public access is disabled"),
        ("security.tls", True, "requires secure transport"),
    ],
}
OPTIONAL = {
    8: ["vpc"],
    16: ["athena", "cloudtrail"],
    14: ["vpc"],
    76: ["fis"],
    20: ["vpc", "ec2"],
}


def build(source):
    groups = [
        [row for row in source["cases"] if row["difficulty"] == level][:6]
        for level in range(1, 6)
    ]
    selected = [group[index] for index in range(6) for group in groups]
    cases = []
    for original in selected:
        identifier = original["reference"]["row_number"]
        prompt = original["steps"][0]["message"]
        spec = empty_spec()
        labels = [
            ("services." + name, True, quote) for name, quote in SERVICES[identifier]
        ]
        labels += [
            ("constraints.output_format", "cloudformation", "CloudFormation"),
            *EXTRA.get(identifier, []),
        ]
        for field, value, quote in labels:
            if quote not in prompt:
                raise ValueError((identifier, field, quote))
            if field.startswith("services."):
                spec["services"].append(field.split(".", 1)[1])
            elif field == "region":
                spec["region"] = value
            else:
                section, name = field.split(".", 1)
                spec[section][name] = value
            spec["evidence"][field] = [quote]
        validate_spec(spec)
        cases.append(
            {
                "id": original["id"],
                "level": "clear",
                "user_prompt": prompt,
                "history": [],
                "source_difficulty": original["difficulty"],
                "source_title": original["title"],
                "source_row_number": identifier,
                "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
                "gold_spec": spec,
                "scored_fields": SCOPE,
                "optional_services": OPTIONAL.get(identifier, []),
                "case_insensitive_fields": [
                    "constraints.output_format",
                    "storage.database_engine",
                ],
                "required_questions": [],
                "valid_assumptions": [],
                "evaluate_questions": False,
                "evaluate_conflicts": False,
                "evaluate_assumptions": False,
                "source": "Unmodified IaCGen prompt; manually scoped explicit-fact annotation, not complete architecture gold.",
            }
        )
    return cases


def main():
    source_path = ROOT.parent / "app/eval/iacgen-native.json"
    source = json.loads(source_path.read_text())
    output = ROOT / "eval/requirements/iacgen-native-v1"
    output.mkdir(parents=True, exist_ok=True)
    cases = build(source)
    document = {
        "schema": "magi.requirements-iacgen-scoped.v1",
        "upstream": source["source"],
        "revision": source["revision"],
        "source_sha256": source["source_sha256"],
        "source_import_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
        "selection": "First six upstream cases per difficulty; interleaved across levels 1-5. Screen is first two per level.",
        "annotation_scope": SCOPE,
        "limitations": [
            "Original CloudFormation wording is preserved; this measures requirement extraction, not Terraform generation.",
            "Gold covers declared typed fields only, not every AWS-specific property in the long prompts.",
            "Reference templates/resources are not user facts and are never sent to the model.",
            "Questions, conflicts and marked assumptions lack upstream gold and are not scored.",
            "Optional services are explicitly declared ambiguous references, neither rewarded nor penalized.",
            "No native DPIaC-Eval deployability score, AWS apply, LocalStack or scanner pass is claimed.",
        ],
        "cases": cases,
    }
    with (output / "cases.json").open("x") as stream:
        stream.write(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    shutil.copyfile(ROOT.parent / "app/eval/IaCGen-LICENSE", output / "IaCGen-LICENSE")
    manifest = {
        "cases": len(cases),
        "screen_ids": [case["id"] for case in cases[:10]],
        "case_ids": [case["id"] for case in cases],
        "dataset_sha256": hashlib.sha256(
            (output / "cases.json").read_bytes()
        ).hexdigest(),
        "author_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "source_revision": source["revision"],
        "source_csv_sha256": source["source_sha256"],
    }
    with (output / "manifest.json").open("x") as stream:
        stream.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(
        json.dumps(
            {
                "cases": len(cases),
                "by_difficulty": {
                    str(i): sum(c["source_difficulty"] == i for c in cases)
                    for i in range(1, 6)
                },
                "output": str(output),
            }
        )
    )


if __name__ == "__main__":
    main()
