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
        after = re.match(r"\s+(?:is |are )?(?:disabled|not needed|removed)\b", text[match.end():])
        wanted = not (close or NO.search(clause) or after)
    return wanted


def quantity(text, noun):
    """Largest number stated for a resource; ordinals such as 'the second' are not counts."""
    found = [int(m[1]) if m[1].isdigit() else NUMBERS[m[1]]
             for m in re.finditer(QUANTITY + r"(?:" + noun + r")\b", plain(text))]
    return max(found, default=0)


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


def explain(message, language):
    """Say which parts are missing. Only known labels are shown; model text stays in diagnostics."""
    prefix = "Ngoài catalog: "
    if not str(message).startswith(prefix):
        return None
    parts = list(dict.fromkeys(KNOWN[item.casefold()] for item in message[len(prefix):].split("; ")
                               if item.casefold() in KNOWN))
    if len(parts) > 1 and "Kết nối mạng ngoài mẫu cô lập" in parts:
        parts.remove("Kết nối mạng ngoài mẫu cô lập")
    if not parts:
        return None
    words = VIETNAMESE if language == "vi" else ENGLISH
    names = ", ".join(words.get(part, part) for part in parts)
    if language == "vi":
        return (f"Danh mục AWS hiện tại chưa hỗ trợ: {names}. Mình chưa tạo gì, để không giao thiếu phần bạn cần.\n\n"
                "Bạn có thể bỏ các phần này rồi gửi lại, hoặc chọn một mẫu có sẵn: máy chủ chạy website, "
                "mạng riêng với EC2 cô lập, kho S3 riêng tư.")
    return (f"The current AWS catalog does not support: {names}. Nothing was generated, so no part goes missing unnoticed.\n\n"
            "You can leave these parts out and send the request again, or pick a ready template: a website server, "
            "a private network with an isolated EC2 instance, or private S3 storage.")
