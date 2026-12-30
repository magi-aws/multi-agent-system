"""Map published Terraform to priced usage; unknown costs remain explicit omissions."""

from dataclasses import asdict, dataclass
import math

from ..traffic import group_instance


CALCULATOR_URL = "https://calculator.aws/#/"
DEFAULT_USAGE = {
    "monthly_hours": 730, "operating_system": "Linux", "root_disk_gb": 20,
    "s3_storage_gb": 100, "s3_put_requests": 1000, "s3_get_requests": 10000,
}


def validate_usage(value: dict) -> dict:
    if not isinstance(value, dict) or set(value) != set(DEFAULT_USAGE):
        raise ValueError("Provide all monthly usage fields.")
    result = dict(value)
    if result["operating_system"] not in ("Linux", "Windows"):
        raise ValueError("Choose Linux or Windows for the EC2 cost scenario.")
    limits = {"monthly_hours": 744, "root_disk_gb": 16384, "s3_storage_gb": 1e9,
              "s3_put_requests": 1e12, "s3_get_requests": 1e12}
    for key, maximum in limits.items():
        number = result[key]
        if type(number) not in (int, float) or not math.isfinite(number) or not 0 <= number <= maximum:
            raise ValueError(f"Invalid monthly usage: {key}.")
        if key.endswith("requests") and number != int(number):
            raise ValueError("Request counts must be whole numbers.")
    if result["root_disk_gb"] < 1:
        raise ValueError("Root disk size must be at least 1 GiB.")
    return result


@dataclass(frozen=True)
class UsageLine:
    key: str
    address: str
    label: str
    service: str
    amount: float
    unit: str
    filters: dict[str, str]


def plan_cost(document: dict, usage: dict, source_sha256: str) -> dict:
    """Use quantities from the scenario, never infer traffic or storage from Terraform."""
    usage = validate_usage(usage)
    region = document.get("provider", {}).get("aws", {}).get("region")
    lines = []
    omissions = [
        "Taxes, AWS Support, Free Tier, credits, Savings Plans and Reserved Instances are excluded.",
        "Data transfer, snapshots, CPU surplus credits and additional IOPS/throughput are excluded.",
    ]
    assumptions = ["Monthly usage is an editable scenario, not measured usage or a guaranteed bill."]
    resources = document.get("resource", {})
    instances = {"aws_instance." + n: p for n, p in resources.get("aws_instance", {}).items()}
    groups = resources.get("aws_autoscaling_group", {})
    for name, group in groups.items():
        instances["aws_autoscaling_group." + name] = group_instance(resources, group)
        assumptions.append(f"Auto Scaling uses the initial capacity ({group['desired_capacity']}) all month.")
    buckets = resources.get("aws_s3_bucket", {})
    if instances:
        assumptions.append("EC2 uses On-Demand shared tenancy and the selected OS; AMI licensing must match this scenario.")
        assumptions.append("Undeclared root disks are assumed gp3 at the entered size; the actual AMI may use another size/type.")
    if buckets:
        assumptions.append("S3 usage is per bucket, in S3 Standard; include all retained object versions in stored GiB.")
        omissions.append("S3 retrieval, replication, lifecycle transitions and other request classes are excluded.")
    if not isinstance(region, str) or not region or "${" in region:
        omissions.append("The AWS region is unresolved; usage cannot be priced.")
        return _plan([], usage, source_sha256, None, assumptions, omissions, bool(instances), bool(buckets))

    def add(address, label, service, amount, unit, filters):
        lines.append(asdict(UsageLine(f"L{len(lines)}", address, label, service, amount, unit,
                                     {"regionCode": region, **filters})))

    for address, config in instances.items():
        count = groups.get(address.removeprefix("aws_autoscaling_group."), {}).get("desired_capacity", 1)
        if any(key in config for key in ("count", "for_each", "launch_template", "instance_market_options", "host_id", "tenancy")):
            omissions.append(f"{address}: instance multiplicity, tenancy or purchase options need a separate cost mapping.")
            continue
        instance_type = config.get("instance_type")
        if not isinstance(instance_type, str) or "${" in instance_type:
            omissions.append(f"{address}: instance type is unresolved.")
            continue
        add(address, f"EC2 {instance_type}", "AmazonEC2", usage["monthly_hours"] * count, "Hrs", {
            "productFamily": "Compute Instance", "instanceType": instance_type,
            "tenancy": "Shared", "operatingSystem": usage["operating_system"],
            "preInstalledSw": "NA", "capacitystatus": "Used",
        })
        disk = config.get("root_block_device", {})
        disk_type = disk.get("volume_type", "gp3") if isinstance(disk, dict) else None
        size = disk.get("volume_size", usage["root_disk_gb"]) if isinstance(disk, dict) else None
        if disk_type == "gp3" and type(size) in (int, float) and math.isfinite(size) and size > 0:
            add(address, "EBS root disk (gp3)", "AmazonEC2", size * count, "GB-Mo",
                {"productFamily": "Storage", "volumeApiName": "gp3"})
        else:
            omissions.append(f"{address}: root volume size/type cannot be priced by the gp3 mapper.")
        if config.get("ebs_block_device"):
            omissions.append(f"{address}: additional attached disks are not included.")
        if config.get("associate_public_ip_address") is True:
            omissions.append(f"{address}: public IPv4 charges are not included.")
    for name, config in buckets.items():
        address = f"aws_s3_bucket.{name}"
        if any(key in config for key in ("count", "for_each")):
            omissions.append(f"{address}: bucket multiplicity is unresolved.")
            continue
        add(address, "S3 Standard storage", "AmazonS3", usage["s3_storage_gb"], "GB-Mo",
            {"productFamily": "Storage", "volumeType": "Standard"})
        for key, group, label in (("s3_put_requests", "S3-API-Tier1", "S3 PUT/COPY/POST/LIST"),
                                  ("s3_get_requests", "S3-API-Tier2", "S3 GET and other tier-2 requests")):
            add(address, label, "AmazonS3", usage[key], "Requests",
                {"productFamily": "API Request", "group": group})
    if "aws_scheduler_schedule" in resources and "aws_lambda_function" in resources and region == "us-east-1":
        # Public us-east-1 first-tier list prices. Never infer training hours or model tokens.
        from decimal import Decimal
        add("aws_cloudwatch_log_group.function", "CloudWatch Logs ingestion", "AmazonCloudWatch", 1, "GB", {})
        add("aws_cloudwatch_log_group.function", "CloudWatch Logs storage", "AmazonCloudWatch", 1, "GB-Mo", {})
        subtotal = Decimal(0)
        for line, rate in zip(lines, ("0.023", "0.000005", "0.0000004", "0.50", "0.03")):
            service = "s3" if line["service"] == "AmazonS3" else "cloudwatch"
            cost = Decimal(str(line["amount"])) * Decimal(rate)
            if line["unit"] == "GB-Mo" and service == "s3" and line["amount"] > 51200:
                line.update(status="UNPRICED", monthly_cost=None)
                continue
            line.update(status="PRICED", monthly_cost=str(cost), price_source=f"https://aws.amazon.com/{service}/pricing/")
            subtotal += cost
        omissions.append("Amazon Bedrock model usage depends on usage.")
        if "aws_sagemaker_pipeline" in resources:
            omissions.append("SageMaker training and processing cost depends on usage.")
        omissions.append("Lambda, alarms, events, image storage and model imports are excluded.")
        return {**_plan(lines, usage, source_sha256, region, assumptions, omissions, False, True),
                "provider": "aws-public", "status": "PARTIAL", "monthly_subtotal": str(subtotal), "llmops": True}
    hours = usage["monthly_hours"]
    for name, lb in resources.get("aws_lb", {}).items():
        family = lb["load_balancer_type"].title()
        add("aws_lb." + name, family + " Load Balancer", "AWSELB", hours, "Hrs",
            {"productFamily": "Load Balancer-" + family})
    for name in resources.get("aws_nat_gateway", {}):
        add("aws_nat_gateway." + name, "NAT gateway", "AmazonEC2", hours, "Hrs", {"productFamily": "NAT Gateway"})
    for name, db in resources.get("aws_db_instance", {}).items():
        engine = {"postgres": "PostgreSQL", "mysql": "MySQL", "mariadb": "MariaDB"}.get(db.get("engine"))
        if engine:
            add("aws_db_instance." + name, "RDS " + engine, "AmazonRDS", hours, "Hrs",
                {"productFamily": "Database Instance", "instanceType": db["instance_class"],
                 "databaseEngine": engine, "deploymentOption": "Multi-AZ" if db.get("multi_az") else "Single-AZ"})
    for name, service in resources.get("aws_ecs_service", {}).items():
        if service.get("launch_type") != "FARGATE":
            continue
        task = resources["aws_ecs_task_definition"][service["task_definition"].split(".")[1]]
        for key, label, unit in [("cpu", "vCPU", "hours"), ("memory", "memory", "GB-Hours")]:
            amount = hours * service["desired_count"] * int(task[key]) / 1024
            add("aws_ecs_service." + name, "Fargate " + label, "AmazonECS", amount, unit,
                {"productFamily": "Compute"})
    if resources.keys() & {"aws_lb", "aws_nat_gateway", "aws_db_instance", "aws_ecs_service"}:
        omissions.append("Hourly operation only. Load balancer capacity, NAT traffic, RDS storage and logs are excluded.")
        for line in lines:
            if line["address"].startswith(("aws_lb.", "aws_nat_gateway.", "aws_db_instance.", "aws_ecs_service.")):
                line.update(status="UNPRICED", monthly_cost=None)
    included = {"aws_autoscaling_group", "aws_autoscaling_policy", "aws_launch_template", "aws_lb", "aws_nat_gateway", "aws_db_instance", "aws_ecs_service",
                "aws_instance", "aws_s3_bucket", "aws_s3_bucket_public_access_block",
                "aws_s3_bucket_server_side_encryption_configuration", "aws_s3_bucket_versioning",
                "aws_vpc", "aws_subnet", "aws_security_group", "aws_route_table", "aws_route_table_association"}
    if "aws_cloudfront_distribution" in resources:
        omissions.append("Amazon CloudFront requests and data transfer out are excluded from S3 storage and request estimates.")
    for kind in resources.keys() - included:
        omissions.append(f"{kind}: no cost mapping yet; not included in the subtotal.")
    # A size written in Terraform wins, so the usage form must not offer a value that does nothing.
    undeclared = any(not isinstance(config.get("root_block_device"), dict) or "volume_size" not in config["root_block_device"]
                     for config in instances.values())
    return {**_plan(lines, usage, source_sha256, region, assumptions, omissions, bool(instances), bool(buckets)),
            "root_disk_editable": undeclared}


def _plan(lines, usage, digest, region, assumptions, omissions, ec2, s3):
    return {"schema": "magi.monthly-cost.v1", "source_sha256": digest, "region": region,
            "provider": "aws-calculator", "rate_type": "BEFORE_DISCOUNTS", "currency": "USD",
            "status": "NOT_ESTIMATED", "monthly_subtotal": None, "usage": usage,
            "has_ec2": ec2, "has_s3": s3, "lines": lines, "assumptions": assumptions,
            "exclusions": omissions, "calculator_url": CALCULATOR_URL}
