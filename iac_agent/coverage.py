"""Name every requested part the isolated catalog would leave out.

The intake step may miss a part, whoever performs it: the offline parser or a
model. Publishing the rest as a success hides that. This check reads the user's
own words, so a part is either built or named in the refusal.
"""

import re
import unicodedata


def plain(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()).replace("đ", "d")
                   if not unicodedata.combining(c))


# Label shown to the user, then what they may call it (accents removed).
PARTS = [
    ("internet gateway", r"internet gateways?|igw"),
    ("NAT gateway", r"nat(?: gateways?| instances?)?"),
    ("Elastic IP", r"elastic ips?|eips?"),
    ("route", r"routes?(?! ?tables?| ?53|-tables?)"),
    ("security group rule", r"security group rules?"),
    ("open port", r"(?:mo|open(?:s|ing)?|allow(?:s|ing)?|cho phep)\b[^.;\n]{0,40}?\b(?:ports?|cong|ssh|https?|rdp)"),
    ("SSH key pair", r"key pairs?"),
    ("IAM", r"iam|instance profiles?"),
    ("KMS", r"kms"),
    ("load balancer", r"load balancers?|alb|nlb|elb"),
    ("target group", r"target groups?"),
    ("listener", r"listeners?"),
    ("Aurora", r"aurora"),
    ("CloudWatch alarm", r"(?:cloudwatch )?alarms?"),
    ("CloudWatch Logs", r"log groups?|cloudwatch logs"),
    ("Auto Scaling", r"auto ?-?scaling|asg"),
    ("RDS", r"rds|aurora|db subnet groups?"),
    ("DynamoDB", r"dynamodb"),
    ("ElastiCache", r"elasticache|redis"),
    ("ECS", r"ecs|fargate"),
    ("EKS", r"eks|kubernetes"),
    ("ECR", r"ecr"),
    ("Lambda", r"lambda"),
    ("API Gateway", r"api gateways?"),
    ("CloudFront", r"cloudfront"),
    ("Route 53", r"route ?53"),
    ("CloudWatch", r"cloudwatch"),
    ("SNS", r"sns"),
    ("SQS", r"sqs"),
    ("EFS", r"efs"),
    ("Secrets Manager", r"secrets? manager"),
    ("VPN", r"vpn"),
    ("VPC peering", r"(?:vpc )?peering"),
    ("Transit Gateway", r"transit gateways?"),
    ("VPC endpoint", r"(?:vpc|gateway|interface) endpoints?"),
    ("VPC flow logs", r"flow logs?"),
    ("network ACL", r"n(?:etwork )?acls?"),
    ("Availability Zone", r"[a-z]{2}-[a-z]+-\d[a-f]"),
    ("DNS hostnames", r"dns hostnames?"),
    ("tags", r"(?:name |environment )?tags?"),
    ("public IP", r"public ip(?:s|v4)?(?: address(?:es)?)?|ip public|ip cong khai"),
    ("user data", r"user[ _-]data"),
]
SAME = {"RDS": "rds", "DynamoDB": "dynamodb", "ECS": "ecs", "EKS": "eks", "Lambda": "lambda",
        "CloudFront": "cloudfront", "VPC endpoint": "gateway endpoint", "KMS": "sse-kms"}
NUMBERS = {word: value for value, words in enumerate((
    "a an one mot", "two hai", "three ba", "four bon", "five nam", "six sau", "seven bay",
    "eight tam", "nine chin", "ten muoi"), 1) for word in words.split()}
QUANTITY = r"\b(\d+|" + "|".join(NUMBERS) + r")\s+(?:(?:private|public|isolated|new|con|may|cai|bang|may ao)\s+){0,2}"
COMPOUND = r"(?!\s+(?:rules?|associations?|attachments?|polic(?:y|ies)|profiles?|gateways?|groups?)\b)"
NO = re.compile(r"\b(?:no|not|without|don'?t|never|remove|drop|skip|khong|bo|xoa|chua can|cam|tat|disabled?|turn off)\b")
CUSTOM_NAME = r"\b(?:dat ten la|ten la|named|called|with the name)\s+([a-z0-9][a-z0-9.-]*[-.0-9][a-z0-9.-]*[a-z0-9])"
RESTART = re.compile(r"[.;\n]|\b(?:but|nhung|them|add|also|create|tao|kem theo|with|co)\b")


def _wanted(text, pattern):
    """The last mention decides, so a later change can add or remove a part."""
    wanted = False
    for match in re.finditer(r"(?<![\w-])(?:" + pattern + r")(?![\w-])", text):
        before = text[max(0, match.start() - 90):match.start()]
        # "khong co NAT" and "without NAT" keep their negation next to the verb.
        close = re.search(r"(?:khong(?: can| co| dung| mo)?|chua can|no|not|without|bo|xoa|remove|drop)\s+(?:\w+\s+){0,2}$", before)
        clause = before[max([m.end() for m in RESTART.finditer(before)], default=0):]
        after = re.match(r"\s+(?:assignment )?(?:is |are )?(?:disabled|not needed|removed)\b", text[match.end():])
        wanted = not (close or NO.search(clause) or after)
    return wanted


def quantity(text, noun):
    """Largest number stated for a resource; ordinals such as 'the second' are not counts."""
    # A later line is a change request, so its number replaces the earlier one.
    for line in reversed(plain(text).splitlines()):
        found = [int(m[1]) if m[1].isdigit() else NUMBERS[m[1]]
                 for m in re.finditer(QUANTITY + r"(?:" + noun + r")\b" + COMPOUND, line)]
        if found:
            return max(found)
    return 0


def uncovered(request, answers, facts):
    text = plain("\n".join([request, *(a["value"] for a in answers)]))
    missing = [label for label, pattern in PARTS if _wanted(text, pattern)
               and not (label == "public IP" and facts.get("access") == "conflict")]
    if "security group rule" in missing and "open port" in missing:
        missing.remove("security group rule")
    # The EC2 template owns exactly one closed security group.
    groups = quantity(text, "security groups?")
    if groups > 1 or not facts.get("ec2") and _wanted(text, r"security groups?(?! rules?)"):
        missing.append("security group")
    if quantity(text, "vpcs?") > 1:
        missing.append("multiple VPCs")
    if quantity(text, "route tables?") > 1:
        missing.append("multiple route tables")
    if quantity(text, r"(?:ec2|ec2 instances?|instances?)") > 1:
        missing.append("multiple EC2 instances")
    if quantity(text, r"(?:s3|s3 buckets?|buckets?)") > 1:
        missing.append("multiple S3 buckets")
    setting = r"(?:block ?public ?\w*|ignore ?public ?acls?|restrict ?public ?buckets?|public access block)"
    if facts.get("s3") and re.search(
            r"\b(?:tat|disable|turn off)\b[^.;\n]{0,30}\b" + setting + r"|" + setting + r"[^.;\n]{0,90}\bdisabled\b", text):
        missing.append("S3 công khai")
    if not facts.get("s3") and re.search(CUSTOM_NAME, text):
        missing.append("custom names")
    return missing


BUILT_BY = {
    "listener": ("elbv2.listener",), "CloudWatch alarm": ("cloudwatch.alarm",), "CloudWatch Logs": ("logs.group",),
    "load balancer": ("elbv2.load_balancer",), "target group": ("elbv2.target_group",),
    "RDS": ("rds.instance", "rds.subnet_group"), "ECS": ("ecs.cluster", "ecs.task_definition", "ecs.service"),
    "CloudWatch": ("logs.group", "cloudwatch.alarm"), "SQS": ("sqs.queue",),
    "internet gateway": ("ec2.internet_gateway",), "NAT gateway": ("ec2.nat_gateway",), "Elastic IP": ("ec2.eip",),
    "route": ("ec2.route",), "DynamoDB": ("dynamodb.table",), "security group": ("ec2.security_group",),
}
COUNTED = {
    "ec2.vpc": r"vpcs?", "ec2.subnet": r"subnets?", "ec2.route_table": r"route tables?",
    "ec2.security_group": r"security groups?", "ec2.instance": r"ec2|ec2 instances?|instances?",
    "s3.bucket": r"s3|s3 buckets?|buckets?", "ec2.nat_gateway": r"nat gateways?", "ec2.eip": r"elastic ips?",
    "iam.role": r"iam roles?|roles?|role iam", "dynamodb.table": r"dynamodb tables?|bang dynamodb",
    "ec2.route_table_association": r"route table associations?", "ec2.security_group_rule": r"security group rules?",
    "iam.instance_profile": r"(?:iam )?instance profiles?", "iam.policy": r"iam polic(?:y|ies)|policy iam",
    "iam.role_policy": r"inline (?:iam )?role polic(?:y|ies)",
    "iam.role_policy_attachment": r"(?:iam )?role policy attachments?|policy vao",
}


def omitted(request, answers, blueprint):
    """Parts the person asked for that a model left out of its blueprint."""
    text = plain("\n".join([request, *(a["value"] for a in answers)]))
    rows = blueprint["resources"]
    types = {row["type"] for row in rows}
    names = {key for row in rows for key, value in row["properties"].items() if value not in (None, False)}
    present = {label for label, kinds in BUILT_BY.items() if types.intersection(kinds)}
    if {"ingress", "egress"} & names or "ec2.security_group_rule" in types:
        present |= {"open port", "security group rule"}
    if "ec2.route_table" in types and "ec2.internet_gateway" in types:
        present.add("route")
    if any(kind.startswith("iam.") for kind in types):
        present.add("IAM")
    present |= {label for label, keys in {
        "SSH key pair": ("key_name",), "Availability Zone": ("availability_zone",), "tags": ("tags",),
        "public IP": ("associate_public_ip_address", "map_public_ip_on_launch"),
        "KMS": ("server_side_encryption_configuration", "server_side_encryption")}.items() if names.intersection(keys)}
    if "ec2.eip" in types:
        present.add("public IP")
    if any("enable_dns_hostnames" in row["properties"] for row in rows):
        present.add("DNS hostnames")
    missing = [label for label, pattern in PARTS if label not in present and _wanted(text, pattern)]
    for kind, noun in COUNTED.items():
        have = sum(row["properties"].get("count", 1) for row in rows if row["type"] == kind)
        if quantity(text, noun) > have and _wanted(text, noun):
            missing.append(kind)
    return missing


VIETNAMESE = {
    "open port": "mở port", "route": "tuyến đường (route)", "security group rule": "quy tắc security group",
    "multiple VPCs": "nhiều VPC", "multiple route tables": "nhiều route table",
    "multiple EC2 instances": "nhiều máy EC2", "multiple S3 buckets": "nhiều bucket S3",
    "custom names": "tên riêng cho thành phần", "tags": "gắn tag", "public IP": "IP public",
    "SSH key pair": "SSH key pair", "Availability Zone": "chọn Availability Zone",
}
ENGLISH = {"S3 công khai": "public S3 access", "Dùng VPC có sẵn": "using an existing VPC",
           "Kết nối mạng ngoài mẫu cô lập": "network access outside the isolated template"}
KNOWN = {label.casefold(): label for label in [
    *(label for label, _ in PARTS), *VIETNAMESE, *ENGLISH, "security group", "S3 lifecycle/retention"]}
KNOWN.update({word: label for label, word in SAME.items()})


SERVICES = {"rds": "RDS", "elbv2": "load balancer", "ecs": "ECS", "lambda": "Lambda", "sqs": "SQS", "sns": "SNS",
            "kms": "KMS", "logs": "CloudWatch Logs", "cloudwatch": "CloudWatch", "efs": "EFS"}
CONFLICTS = {
    "blueprint.empty": ("a package where every part is still undecided", "gói mà mọi thành phần đều chưa được quyết định"),
    "ec2.route.destination_cidr_block": ("two routes to the same destination in one route table",
                                         "hai route cùng đích trong một route table"),
    "ec2.route_table_association.subnet_id": ("one subnet attached to two route tables", "một subnet gắn hai route table"),
    "ec2.internet_gateway.vpc_id": ("two internet gateways in one VPC", "hai internet gateway trong một VPC"),
    "ec2.nat_gateway.allocation_id": ("two NAT gateways sharing one Elastic IP", "hai NAT gateway dùng chung một Elastic IP"),
    "ec2.security_group_rule.duplicate": ("identical security group rules", "các quy tắc security group trùng nhau"),
    "ec2.security_group_rule.inline": ("rules written both inside and outside one security group",
                                       "quy tắc viết cả bên trong lẫn bên ngoài một security group"),
    "ec2.subnet.cidr_block": ("subnet ranges that overlap or fall outside the VPC", "dải IP subnet trùng nhau hoặc nằm ngoài VPC"),
    "network.zone_count": ("inconsistent subnet counts or an unsupported number of zones",
                           "số subnet không khớp hoặc số zone ngoài phạm vi hỗ trợ"),
    "ec2.subnet.availability_zone": ("an Availability Zone outside the chosen region", "Availability Zone không thuộc Region đã chọn"),
}


def explain(message, language):
    """Say which parts are missing. Only known labels are shown; model text stays in diagnostics."""
    prefix = "Ngoài catalog: "
    if not str(message).startswith(prefix):
        return None
    if message.startswith(prefix + "blueprint; "):
        fields = message[len(prefix + "blueprint; "):].split("; ")
        if all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,159}", field) for field in fields):
            names = ", ".join(dict.fromkeys(
                CONFLICTS[field][language == "vi"] if field in CONFLICTS else
                SERVICES.get(field.split(".")[0], field) for field in fields))
            if language == "vi":
                return f"Danh mục AWS hiện tại chưa hỗ trợ: {names}. Mình chưa tạo code vì thiết kế sẽ thiếu những phần này."
            return f"The current AWS catalog does not support: {names}. I haven’t generated code because the design would be incomplete."
    parts = list(dict.fromkeys(KNOWN[item.casefold()] for item in message[len(prefix):].split("; ")
                               if item.casefold() in KNOWN))
    if len(parts) > 1 and "Kết nối mạng ngoài mẫu cô lập" in parts:
        parts.remove("Kết nối mạng ngoài mẫu cô lập")
    if not parts:
        return None
    words = VIETNAMESE if language == "vi" else ENGLISH
    names = ", ".join(words.get(part, part) for part in parts)
    if language == "vi":
        return (f"Danh mục AWS hiện tại chưa hỗ trợ: {names}. Mình chưa tạo code vì thiết kế sẽ thiếu những phần này.\n\n"
                "Bạn có thể bỏ các phần này rồi gửi lại, hoặc chọn một mẫu có sẵn: server chạy website, "
                "VPC với EC2 cô lập, S3 bucket riêng tư.")
    return (f"The current AWS catalog does not support: {names}. I haven’t generated code because the design would be incomplete.\n\n"
            "You can leave these parts out and send the request again, or pick a ready template: a website server, "
            "a private network with an isolated EC2 instance, or private S3 storage.")
