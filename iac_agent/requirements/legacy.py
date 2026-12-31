"""Project existing app facts into the evaluation contract, without reading gold."""

import re

from .contract import empty_spec

REGIONS = {
    "tokyo": "ap-northeast-1",
    "singapore": "ap-southeast-1",
    "sydney": "ap-southeast-2",
    "oregon": "us-west-2",
    "frankfurt": "eu-central-1",
    "ireland": "eu-west-1",
    "n. virginia": "us-east-1",
}
ALIASES = {
    "region": "region",
    "aws_region": "region",
    "vpc_cidr": "networking.vpc_cidr",
    "subnet_cidr": "networking.subnet_cidrs",
    "subnet_cidrs": "networking.subnet_cidrs",
    "instance_type": "compute.instance_type",
    "size": "compute.instance_type",
    "ami": "compute.ami",
    "ec2_count": "compute.count",
    "s3_count": "storage.bucket_count",
    "bucket_name": "storage.bucket_name",
    "versioning": "storage.versioning",
    "network_isolation": "networking.access",
    "access": "networking.access",
    "internet_access": "networking.access",
    "public_ip": "networking.public_ip",
    "encryption": "security.encryption",
    "kms_key_id": "security.kms_key_id",
    "ssh": "security.ssh",
    "runtime": "compute.runtime",
    "monthly_budget": "budget.maximum_monthly_usd",
    "budget": "budget.maximum_monthly_usd",
    "cost_preference": "budget.preference",
    "sla": "ha_dr.availability_percent",
    "rpo": "ha_dr.rpo_minutes",
    "rto": "ha_dr.rto_minutes",
    "throughput": "scale.requests_per_second",
    "application": "constraints.application",
    "delivery": "constraints.delivery",
    "min_instances": "scale.min_instances",
    "max_instances": "scale.max_instances",
    "concurrent_users": "scale.concurrent_users",
    "monthly_active_users": "scale.monthly_active_users",
    "public_access": "security.public_access",
}


def _value(field, quote):
    text = quote.casefold()
    if field == "region":
        match = re.search(r"\b[a-z]{2}(?:-gov)?-[a-z]+-\d+\b", text)
        return (
            match[0]
            if match
            else next((code for name, code in REGIONS.items() if name in text), None)
        )
    if field == "networking.subnet_cidrs":
        return re.findall(r"\d+(?:\.\d+){3}/\d+", quote) or None
    if field == "compute.instance_type":
        match = re.search(r"\b[a-z][a-z0-9]*\d[a-z0-9]*\.[a-z0-9]+\b", quote)
        return match[0] if match else None
    if field == "compute.ami":
        match = re.search(r"ami-[a-z0-9]+", quote)
        return (
            match[0]
            if match
            else ("variable" if re.search(r"variable|biến|input", text) else None)
        )
    if field in {
        "storage.versioning",
        "networking.public_ip",
        "security.public_access",
        "security.ssh",
    }:
        return not bool(
            re.search(r"\b(?:no|not|without|disable|off|không|tắt)\b", text)
        )
    if field == "networking.access":
        return "isolated" if re.search(r"isolated|cô lập|no internet", text) else None
    if field == "budget.preference":
        return "low_cost" if re.search(r"low.cost|chi phí thấp", text) else None
    if field == "security.encryption":
        if re.search(r"\b(?:no|not|không)\b", text):
            return None
        return next(
            (
                name
                for name in ("SSE-S3", "SSE-KMS", "KMS", "AES256")
                if name.casefold() in text
            ),
            quote,
        )
    if field in {
        "budget.maximum_monthly_usd",
        "ha_dr.availability_percent",
        "ha_dr.rpo_minutes",
        "ha_dr.rto_minutes",
        "scale.requests_per_second",
        "scale.min_instances",
        "scale.max_instances",
        "scale.concurrent_users",
        "scale.monthly_active_users",
        "compute.count",
        "storage.bucket_count",
    }:
        match = re.search(r"\d+(?:\.\d+)?", quote)
        if not match:
            return None
        value = float(match[0])
        return int(value) if value.is_integer() else value
    return quote


def question_field(question):
    """A fixed lexical projection, not a model judge or case-dependent lookup."""
    text = question.casefold()
    for field, pattern in [
        ("ha_dr.rpo_minutes", r"\brpo\b"),
        ("ha_dr.rto_minutes", r"\brto\b"),
        ("storage.versioning", r"versioning"),
        ("networking.subnet_cidrs", r"subnet|dải ip"),
        ("security.iam_policy", r"\biam\b|putobject|chỉ đọc"),
        ("security.public_access", r"bucket.*public|công khai.*(?:bucket|file)"),
        ("scale.concurrent_users", r"concurrent|đồng thời|cùng lúc"),
        ("scale.requests_per_second", r"request.*(?:second|giây)|\brps\b"),
        ("scale.max_instances", r"tối đa.*máy|maximum.*instance"),
        ("compute.instance_type", r"instance type|kích cỡ|cấu hình|sizing"),
        ("region", r"region|khu vực|quốc gia|khách hàng.*(?:đâu|nơi)"),
        ("networking.access", r"inbound|outbound|internet|truy cập|public ip"),
    ]:
        if re.search(pattern, text):
            return field
    return "services"


def from_interpretation(value, messages):
    """Preserve only projected facts; retain raw legacy output beside this projection."""
    required = {
        "scope",
        "intent",
        "goal_change",
        "goal_source_turn",
        "normalized_request",
        "language",
        "facts",
        "missing_information",
        "response",
    }
    if (
        not isinstance(value, dict)
        or not required <= value.keys()
        or set(value) - (required | {"assessment"})
        or value["scope"] not in {"in_scope", "out_of_scope", "unclear"}
        or value["goal_change"] not in {"new", "refine", "none"}
        or value["intent"] not in {"advise", "generate", "answer", "cost", "inspect"}
        or value["language"] not in {"en", "vi"}
        or not isinstance(value["facts"], list)
        or not isinstance(value["missing_information"], list)
        or not isinstance(value["normalized_request"], str)
        or not isinstance(value["response"], str)
    ):
        raise ValueError("Invalid legacy interpretation shape")
    output = empty_spec()
    users = [row["text"] for row in messages if row["role"] == "user"]
    seen = set()
    for fact in value.get("facts", []):
        name, quote = fact.get("name"), fact.get("value")
        turn = fact.get("source_turn")
        if (
            set(fact) != {"name", "value", "source_turn"}
            or not isinstance(name, str)
            or not name.isidentifier()
            or name in seen
            or not isinstance(quote, str)
            or not quote
            or type(turn) is not int
            or not 1 <= turn <= len(users)
            or quote not in users[turn - 1]
        ):
            raise ValueError("Invalid legacy fact source or name")
        seen.add(name)
        field = ALIASES.get(name)
        if field:
            normalized = _value(field, quote)
            if normalized is not None:
                if field == "region":
                    output["region"] = normalized
                else:
                    section, key = field.split(".", 1)
                    output[section][key] = normalized
                output["evidence"][field] = [quote]
    profile = value.get("assessment", {}).get("profile")
    service = {
        "private_s3": "s3",
        "isolated_network": "vpc",
        "isolated_ec2": "ec2",
        "web_server": "ec2",
    }.get(profile)
    if service:
        output["services"] = [service]
        quote = next((text for text in users if service in text.casefold()), None)
        if quote:
            output["evidence"]["services." + service] = [quote]
    questions = value.get("assessment", {}).get("blocking_questions", [])
    output["questions"] = [
        {"field": question_field(question), "question": question}
        for question in questions[:10]
    ]
    # Legacy assumptions are free text. They remain in the raw record rather than
    # being fabricated into field/value assumptions by a second semantic parser.
    return output
