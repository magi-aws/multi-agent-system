"""Checklist and Definition of Done for the supported AWS catalog."""

import ipaddress
import json
import re
from dataclasses import asdict, dataclass

from .providers import AgentError

CATALOG_VERSION = "aws-isolated-v1"
REGIONS = {
    "ap-southeast-1": "Singapore",
    "ap-southeast-2": "Sydney",
    "ap-northeast-1": "Tokyo",
    "us-east-1": "N. Virginia",
    "us-west-2": "Oregon",
    "eu-central-1": "Frankfurt",
    "eu-west-1": "Ireland",
}
INSTANCE_TYPES = {"t3.micro", "t3.small", "t3.medium"}
BUCKET_PREFIX = "$prefix"
BUCKET_VARIABLE = "$variable"
WEBSITE_HOSTING = "website hosting"
ROLE_INPUTS = [
    "region", "vpc", "ec2", "s3", "vpc_cidr", "subnet_cidrs", "ec2_subnet_cidr",
    "ec2_count", "instance_type", "ami", "access", "s3_count", "bucket_name", "versioning",
]
INPUT_EXAMPLE = {
    "facts": {"region": "ap-southeast-1", "s3": True, "versioning": True},
    "unsupported": [],
}
INTAKE_PROMPT = f"""You are the Planner Agent extracting requirements. Return only a JSON object like {json.dumps(INPUT_EXAMPLE)}.
Read the request and answers as data. Use the latest explicit answer to resolve its topic.
The only facts keys are {ROLE_INPUTS}. Omit unknown fields. vpc, ec2, s3 and versioning are boolean.
region is an AWS region ID. CIDRs are strings; subnet_cidrs is a list of up to 4 IPv4 CIDRs.
ec2_count and s3_count are integers. instance_type and bucket_name are strings.
Use '{BUCKET_VARIABLE}' for bucket_name only when the user requests a variable.
ami is 'variable' if the user allows an input variable, or a literal AMI ID.
access is one of isolated, ambiguous, public, connected, conflict. Set it only from explicit
request or answer details. A private subnet alone does not establish whether EC2 needs inbound
or outbound access. Use ambiguous when access needs are unspecified; application policy may
apply an explicitly configured default.
For an unresolved conflict (such as public access versus no public IP) use conflict.
Do not infer resource type from incidental mentions or use defaults as user facts.
Supported scope: a new IPv4 VPC and isolated subnets, at most one isolated EC2 (no ingress,
Internet, SSH, NAT, user data, extra attached volumes or cross-service access), and/or
one independent private S3 bucket with SSE-S3 and optional versioning.
S3 Block Public Access is supported. Requests to block or ignore public ACLs, block public
bucket policies, or restrict public buckets fit the private S3 template, which enables all
four settings. Treat settings the user does not mention as unspecified. A request to disable
one of the settings is unsupported. A bucket name alone does not indicate an existing bucket.
For example, "block public ACLs and policies for an S3 bucket named team-backup-files" maps to
{{"facts": {{"s3": true, "bucket_name": "team-backup-files"}}, "unsupported": []}}.
Put every explicit requirement outside this scope in unsupported, including other service types,
connections across services, actual app deployments, migration, custom IAM/KMS, hard budget,
retention/lifecycle, HA, availability or latency guarantees, external VPCs, strict validation
after apply, or alternate security settings. Do not silently discard requirements. Keep unsupported
empty while an access conflict is unresolved, and represent clear public/connected access in access.
Map an explicit request to recover overwritten files to versioning=true. Do not invent facts.
"""


@dataclass(frozen=True)
class Question:
    id: str
    prompt: str
    reason: str
    suggestions: tuple[str, ...] = ()

    def public(self) -> dict:
        result = asdict(self)
        result["topic"] = self.id
        result["answer_schema"] = {"type": "string"}
        result["options"] = [{"value": value, "label": value} for value in self.suggestions]
        del result["suggestions"]
        return result


CHECKLIST = {
    "workload": Question("workload", "Bạn muốn tạo mạng riêng, máy EC2 cô lập hay nơi lưu file S3?",
                         "Mục đích này quyết định mẫu hạ tầng cần dùng."),
    "region": Question("region", "Bạn muốn đặt resource ở Region nào?",
                       "Có thể chọn AWS Region hoặc cho biết nơi dữ liệu bắt buộc phải lưu.",
                       ("Singapore", "Tokyo", "Frankfurt", "us-east-1")),
    "ec2_access": Question("ec2_access", "Máy EC2 có cần kết nối ra ngoài hoặc có người truy cập vào không?",
                           "Mẫu cô lập phù hợp khi máy không cần kết nối Internet hoặc nhận truy cập.",
                           ("Máy cô lập, không inbound, không NAT",)),
    "public_ip_conflict": Question("public_ip_conflict", "EC2 cần truy cập trực tiếp hay cần giữ máy cô lập?",
                                  "Truy cập trực tiếp qua IPv4 của máy mâu thuẫn với yêu cầu cấm IP công khai.",
                                  ("Giữ máy cô lập, không inbound, không NAT",)),
    "vpc_cidr": Question("vpc_cidr", "Bạn muốn dùng dải mạng riêng nào cho VPC?",
                         "Dải VPC phải là IPv4 CIDR hợp lệ và chứa các subnet."),
    "subnet_cidr_outside_vpc": Question("subnet_cidr_outside_vpc", "Bạn muốn sửa dải IP subnet thành gì?",
                                       "Subnet phải nằm trong VPC, không chồng lấn và dùng CIDR IPv4 hợp lệ."),
    "ec2_subnet": Question("ec2_subnet", "Bạn muốn đặt EC2 trong subnet nào?",
                           "Hãy nêu dải IP subnet mà EC2 cần dùng."),
}

_TYPES = {
    "region": str, "vpc": bool, "ec2": bool, "s3": bool, "vpc_cidr": str,
    "subnet_cidrs": list, "ec2_subnet_cidr": str, "instance_type": str, "ami": str,
    "access": str, "bucket_name": str, "versioning": bool, "ec2_count": int, "s3_count": int,
}


def parse_intake(result: dict) -> tuple[dict, list[str]]:
    def invalid():
        return AgentError("MODEL_OUTPUT_INVALID", "Requirement Agent trả dữ liệu khác schema.")

    if set(result) != {"facts", "unsupported"} or not isinstance(result["facts"], dict):
        raise invalid()
    unsupported = result["unsupported"]
    if not isinstance(unsupported, list) or len(unsupported) > 10 or any(
        type(value) is not str or not 1 <= len(value) <= 240 for value in unsupported
    ):
        raise invalid()
    facts = result["facts"].copy()
    for field, value in list(facts.items()):
        if field not in _TYPES:
            raise invalid()
        if value is None:
            del facts[field]
            continue
        if type(value) is not _TYPES[field] or isinstance(value, str) and not 1 <= len(value) <= 80:
            raise invalid()
    subnets = facts.get("subnet_cidrs", [])
    if len(subnets) > 20 or any(type(cidr) is not str or not 1 <= len(cidr) <= 60 for cidr in subnets):
        raise invalid()
    if facts.get("access") not in {None, "isolated", "public", "connected", "conflict", "ambiguous"}:
        raise invalid()
    return facts, unsupported


def apply_ec2_access_policy(facts: dict, request: str, answers: list[dict], policy: str) -> dict:
    """Resolve EC2 access from user evidence, then apply the configured missing-value policy."""
    if policy not in {"require_explicit", "assume_isolated"}:
        raise ValueError("IAC_EC2_ACCESS_POLICY must be require_explicit or assume_isolated.")
    result = facts.copy()
    if not result.get("ec2"):
        return result
    explicit = fixture_intake(request, answers)["facts"].get("access")
    if explicit is not None:
        result["access"] = explicit
    elif policy == "assume_isolated":
        result["access"] = "isolated"
    else:
        result["access"] = "ambiguous"
    return result


def _network(value: str) -> ipaddress.IPv4Network:
    network = ipaddress.IPv4Network(value)
    if not 16 <= network.prefixlen <= 28:
        raise ValueError
    return network


def valid_bucket(name: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", name)) and ".." not in name and not (
        re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", name)
        or name.startswith(("xn--", "sthree-", "amzn-s3-demo-"))
        or name.endswith(("-s3alias", "--ol-s3", ".mrap", "--x-s3", "--table-s3"))
    )


def complete_subnets(facts: dict, count: int) -> dict:
    """Honour "two subnets" when the user gave fewer address ranges than subnets."""
    given = facts.get("subnet_cidrs") or []
    if not (facts.get("vpc") or facts.get("ec2")) or count <= max(1, len(given)):
        return facts
    if count > 4:
        raise AgentError("UNSUPPORTED_REQUIREMENT", "Catalog hỗ trợ từ một đến bốn subnet.")
    try:
        used = [_network(value) for value in given]
        network = _network(facts.get("vpc_cidr") or (
            str(used[0].supernet(new_prefix=16)) if used else "10.42.0.0/16"))
        size = used[0].prefixlen if used else min(network.prefixlen + 4, 28)
        for candidate in network.subnets(new_prefix=size):
            if len(used) == count:
                break
            if not any(candidate.overlaps(other) for other in used):
                used.append(candidate)
    except ValueError:
        return facts  # ready() asks about an invalid range
    return dict(facts, subnet_cidrs=[str(value) for value in used])


def _vpc_range(text: str, cidrs: list[str]) -> str | None:
    """Find the VPC's own range; the remaining ranges belong to subnets."""
    match = re.search(r"\bvpc\s*(?:cidr\s*)?(\d[\d.]+/\d+)", text) or re.search(
        r"(\d[\d.]+/\d+)\s+vpc\b", text) or re.search(
        r"(?<!in the )(?<!in )(?<!of the )(?<!trong )\bvpc\b"
        r"(?:(?!\bvpc\b|\bsubnets?\b|\bthứ\b|\bthu\b|\bđầu\b|\bdau tien\b|\bfirst\b|\bsecond\b|\d[\d.]+/\d)[^;\n]){0,120}?"
        r"(\d[\d.]+/\d+)", text)
    return match[1] if match and match[1] in cidrs else None


def ready(facts: dict, unsupported: list[str]) -> tuple[dict, list[dict], list[dict]]:
    """Resolve safe defaults and stable questions without delegating the gate to an LLM."""
    ec2, s3 = facts.get("ec2", False), facts.get("s3", False)
    vpc = facts.get("vpc", False) or ec2
    if unsupported:
        raise AgentError("UNSUPPORTED_REQUIREMENT", "Ngoài catalog: " + "; ".join(unsupported))
    if not (vpc or s3):
        return {}, [CHECKLIST["workload"].public()], []
    if facts.get("ec2_count", 1) != 1 or facts.get("s3_count", 1) != 1:
        raise AgentError("UNSUPPORTED_REQUIREMENT", "MVP hỗ trợ tối đa một EC2 và một bucket mỗi run.")
    region = facts.get("region")
    if region and region not in REGIONS:
        raise AgentError("UNSUPPORTED_REQUIREMENT", "AWS Region này chưa được kiểm thử trong catalog.")
    access = facts.get("access")
    if vpc and access in {"public", "connected"}:
        raise AgentError("UNSUPPORTED_REQUIREMENT", "Catalog hiện hỗ trợ mạng và EC2 cô lập, S3 độc lập.")
    instance_type = facts.get("instance_type")
    if ec2 and instance_type and instance_type not in INSTANCE_TYPES:
        raise AgentError("UNSUPPORTED_REQUIREMENT", "Loại EC2 này chưa có trong catalog.")
    ami = facts.get("ami")
    if ec2 and ami not in {None, "variable"} and not re.fullmatch(r"ami-[0-9a-f]{8}([0-9a-f]{9})?", ami):
        raise AgentError("UNSUPPORTED_REQUIREMENT", "AMI cần là một ID hợp lệ hoặc biến đầu vào.")
    bucket = facts.get("bucket_name")
    if s3 and bucket not in {None, BUCKET_VARIABLE} and not valid_bucket(bucket):
        raise AgentError("UNSUPPORTED_REQUIREMENT", "Tên bucket không hợp lệ với mẫu S3.")
    questions = []
    assumptions = []

    def default(field, value, reason):
        assumptions.append({"field": field, "value": value, "reason": reason})
        return value

    if not region:
        questions.append(CHECKLIST["region"].public())
    if vpc and access == "conflict":
        questions.append(CHECKLIST["public_ip_conflict"].public())
    elif ec2 and access != "isolated":
        questions.append(CHECKLIST["ec2_access"].public())

    vpc_cidr, subnets = None, []
    subnet_index = None
    if vpc:
        vpc_cidr = facts.get("vpc_cidr")
        if vpc_cidr is None:
            sample = "10.42.0.0/16"
            if facts.get("subnet_cidrs"):
                try:
                    sample = str(_network(facts["subnet_cidrs"][0]).supernet(new_prefix=16))
                except ValueError:
                    pass
            vpc_cidr = default("vpc_cidr", sample, "Dải VPC mới cho mẫu mạng cô lập.")
        try:
            network = _network(vpc_cidr)
        except ValueError:
            questions.append(CHECKLIST["vpc_cidr"].public())
        else:
            subnets = facts.get("subnet_cidrs")
            if subnets is None:
                default_subnet = str(next(network.subnets(new_prefix=min(network.prefixlen + 4, 28))))
                subnets = default("subnet_cidrs", [default_subnet], "Một subnet trong VPC cô lập.")
            if not 1 <= len(subnets) <= 4:
                raise AgentError("UNSUPPORTED_REQUIREMENT", "Catalog hỗ trợ từ một đến bốn subnet.")
            try:
                subnet_networks = [_network(value) for value in subnets]
                if any(not subnet.subnet_of(network) for subnet in subnet_networks) or any(
                    left.overlaps(right)
                    for index, left in enumerate(subnet_networks) for right in subnet_networks[index + 1:]
                ):
                    raise ValueError
            except ValueError:
                questions.append(CHECKLIST["subnet_cidr_outside_vpc"].public())
            else:
                if ec2:
                    target = facts.get("ec2_subnet_cidr")
                    if target in subnets:
                        subnet_index = subnets.index(target)
                    elif target or len(subnets) > 1:
                        questions.append(CHECKLIST["ec2_subnet"].public())
                    else:
                        subnet_index = 0

    if questions:
        return {}, questions[:3], assumptions
    if ec2:
        instance_type = instance_type or default("instance_type", "t3.micro", "Cỡ máy của mẫu demo.")
        ami = ami or default("ami", "variable", "Giá trị AMI sẽ được cung cấp khi người dùng lập plan.")
    if s3:
        bucket = bucket or default("bucket_name", BUCKET_PREFIX, "Dùng tiền tố để Terraform chọn tên bucket.")
    spec = {
        "region": region, "vpc": vpc, "ec2": ec2, "s3": s3, "vpc_cidr": vpc_cidr, "subnet_cidrs": subnets,
        "ec2_subnet_index": subnet_index, "instance_type": instance_type if ec2 else None,
        "ami": ami if ec2 else None, "bucket_name": bucket if s3 else None,
        "versioning": facts.get("versioning", False) if s3 else False,
    }
    if ec2 and facts.get("tcp_port"):
        port = facts["tcp_port"]
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError
        spec["tcp_port"] = port
        spec["tcp_source"] = str(ipaddress.IPv4Network(facts["tcp_source"]))
    return spec, [], assumptions


def ingress(spec):
    if not spec.get("tcp_port"):
        return []
    return [dict(description="TCP", protocol="tcp", from_port=spec["tcp_port"], to_port=spec["tcp_port"],
                 cidr_blocks=[spec["tcp_source"]], ipv6_cidr_blocks=[], prefix_list_ids=[], security_groups=[],
                 **{"self": False})]


def compile_dod(spec: dict) -> list[dict]:
    criteria = []

    def add(rule, expected, source, description):
        criteria.append({"id": rule, "expected": expected, "source": source,
                         "description": description, "verifier": "terraform_config", "required": True})

    add("aws.region", spec["region"], "region", "Region của AWS Provider.")
    add("catalog.workloads", [spec[key] for key in ("vpc", "ec2", "s3")],
        "workload", "Số lượng và loại resource đúng mẫu.")
    if spec["vpc"]:
        add("vpc.cidr", spec["vpc_cidr"], "vpc_cidr", "Dải IPv4 của VPC.")
        add("subnet.isolated", spec["subnet_cidrs"], "subnet_cidrs", "Subnet thuộc đúng VPC và route table cô lập.")
    if spec["ec2"]:
        add("ec2.subnet_cidr", spec["subnet_cidrs"][spec["ec2_subnet_index"]], "ec2_subnet", "Subnet của EC2.")
        add("ec2.instance_type", spec["instance_type"], "instance_type", "Loại EC2.")
        add("ec2.ami", spec["ami"], "ami", "AMI hoặc biến AMI.")
        if spec.get("tcp_port"):
            add("ec2.ingress", ingress(spec), "tcp_port", "Chỉ cho phép quy tắc TCP đã chọn.")
        add("ec2.isolated", True, "catalog_policy", "Tắt IPv4 công khai, IMDSv2, EBS mã hóa và chặn traffic đi.")
    if spec["s3"]:
        add("s3.private", True, "catalog_policy", "Đúng bucket được chặn public access và dùng SSE-S3.")
        add("s3.name", spec["bucket_name"], "bucket_name", "Tên bucket hoặc cách chọn tên.")
        add("s3.versioning", spec["versioning"], "versioning", "Trạng thái versioning của bucket.")
    return criteria


def file_storage_requested(text):
    if re.search(r"\b(?:file storage|kho (?:tệp|tep|file))\b", text):
        return True
    return bool(re.search(
        r"\b(?:store|keep|save|lưu(?: trữ)?|luu(?: tru)?)\s+(?:(?:my|our|the|các|cac|website|web|blog)\s+){0,3}"
        r"(?:files?|tệp|tep|ảnh|anh|photos?|images?|tài liệu|tai lieu|documents?|backups?|hồ sơ|ho so|(?:customer|client) records)\b", text))


def fixture_intake(request: str, answers: list[dict]) -> dict:
    """Bounded local demo parser. Live providers handle open-ended language."""
    text = " ".join([request, *(a["value"] for a in answers if a["question_id"] == "workload")]).lower()
    facts = {}
    unsupported = []
    for word in ("eks", "rds", "dynamodb", "react", "node.js", "nodejs", "ecs", "lambda",
                 "cloudfront", "getobject", "gateway endpoint", "multi-az", "hipaa", "sse-kms"):
        if re.search(rf"\b{re.escape(word)}\b", text):
            unsupported.append(word)
    excluded = set()
    for group in re.findall(r"(?:không(?: cần)?|khong(?: can)?|chưa cần|bỏ|without|no)\s+((?:vpc|ec2|s3)(?:\s*(?:,|và|or|and)\s*(?:vpc|ec2|s3))*)", text):
        excluded.update(re.findall(r"\b(?:vpc|ec2|s3)\b", group))
    for word in ("vpc", "ec2", "s3"):
        if re.search(rf"\b{word}\b", text):
            facts[word] = word not in excluded
    if "s3" not in facts and (re.search(r"\bbuckets?\b", text) or file_storage_requested(text)):
        facts["s3"] = True
    if "ec2" not in facts and not facts.get("s3") and re.search(r"\b(?:server|máy chủ|may chu)\b", text):
        facts["ec2"] = True
    if "vpc" not in facts and re.search(r"\b(?:subnets?|route tables?)\b", text):
        facts["vpc"] = True  # these cannot exist without a network
    # The offline fixture must refuse requirements its templates cannot implement.
    # Keep a negated feature mention from turning a supported request into a refusal.
    lifecycle_text = re.sub(
        r"(?:không cần|không dùng|chưa cần|without|no)\s+(?:s3\s+)?(?:lifecycle|retention)\b", "", text,
    )
    if facts.get("s3") and (
        re.search(r"\b(?:lifecycle|retention|object lock|glacier)\b", lifecycle_text)
        or re.search(r"(?:xóa|xoá|xoa|delete|expire).{0,40}(?:sau|after)\s*\d+\s*(?:ngày|ngay|days?)\b", lifecycle_text)
    ):
        unsupported.append("S3 lifecycle/retention")
    for kind in ("ec2", "s3"):
        if facts.get(kind) and (count := re.search(rf"\b(\d+)\s+{kind}\b", text)):
            facts[f"{kind}_count"] = int(count[1])
    if facts.get("s3") and re.search(r"\b(?:s3|bucket) (?:public(?![ -]+access[ -]+block\b)|công khai)\b", text):
        unsupported.append("S3 công khai")
    if re.search(r"\b(?:thêm|bật|dùng|qua|với|with)\s+(?:nat|internet gateway|ssh)\b", text):
        unsupported.append("Kết nối mạng ngoài mẫu cô lập")
    if re.search(r"\b(?:existing vpc|vpc (?:có sẵn|hiện có|hiện tại))\b", text):
        unsupported.append("Dùng VPC có sẵn")
    if facts.get("vpc") or facts.get("ec2"):
        # 0.0.0.0/0 is "anyone", never an address range to build.
        cidrs = [value for value in dict.fromkeys(re.findall(r"\d[\d.]+/\d+", text)) if value != "0.0.0.0/0"]
        if own := _vpc_range(text, cidrs):
            facts.update(vpc_cidr=own)
            cidrs.remove(own)
        if cidrs:
            facts["subnet_cidrs"] = cidrs
    instance = re.search(r"\b[a-z][a-z0-9]+[.](?:nano|micro|small|medium|\d*x?large|metal)\b", text)
    if instance:
        facts["instance_type"] = instance[0]
    ami = re.search(r"\bami-[0-9a-f]+\b", text)
    if ami:
        facts["ami"] = ami[0]
    if facts.get("s3") and (name := re.search(
            r"\b(?:tên là|ten la|named|called|with the name)\s+([a-z0-9][a-z0-9.-]*[-.0-9][a-z0-9.-]*[a-z0-9])", text)):
        facts["bucket_name"] = name[1]
    if "tên bucket từ biến" in text or "bucket name from a variable" in text:
        facts["bucket_name"] = BUCKET_VARIABLE
    if "versioning" in text or re.search(
            r"(?:lấy lại|khôi phục|recover|restore).*(?:ghi đè|xóa|xoá|delet|overwrit)|"
            r"(?:xóa|xoá|delet|overwrit).*(?:lấy lại|khôi phục|recover|restore)", text):
        facts["versioning"] = not bool(re.search(r"(?:tắt|disable|không bật)\s+versioning", text))
    region_answers = [answer["value"].lower() for answer in answers if answer["question_id"] == "region"]
    for region_text in region_answers[-1:] or [text]:
        if region_id := re.search(r"\b[a-z]{2}(?:-gov)?-[a-z]+-[0-9]+\b", region_text):
            facts["region"] = region_id[0]
            break
        for code, label in REGIONS.items():
            if label.lower() in region_text:
                facts["region"] = code
                break
    for answer in answers:
        topic, value = answer["question_id"], answer["value"].lower()
        if topic == "vpc_cidr" and (match := re.search(r"\d[\d.]+/\d+", value)):
            facts["vpc_cidr"] = match[0]
        if topic == "subnet_cidr_outside_vpc" and (cidrs := re.findall(r"\d[\d.]+/\d+", value)):
            facts["subnet_cidrs"] = cidrs
        if topic == "ec2_subnet" and (match := re.search(r"\d[\d.]+/\d+", value)):
            facts["ec2_subnet_cidr"] = match[0]
        if topic == "workload":
            for resource in ("vpc", "ec2", "s3"):
                if re.search(rf"\b{resource}\b", value):
                    facts[resource] = True
    if facts.get("ec2") or facts.get("vpc"):
        access_answers = [answer["value"].lower() for answer in answers
                          if answer["question_id"] in {"ec2_access", "public_ip_conflict"}]
        current = access_answers[-1] if access_answers else text
        no_public = bool(re.search(r"(?:không|cấm gán|no) (?:có )?public (?:ip|ipv4)", current))
        public = bool(re.search(r"truy cập trực tiếp|kết nối trực tiếp|public subnet|public ip", current))
        isolated = bool(re.search(
            r"\b(?:cô lập|isolated)\b|"
            r"\b(?:không|no)\s+(?:inbound|ingress)\s+(?:hoặc|or)\s+(?:nat|outbound)\b|"
            r"(?:không|no) (?:inbound|ingress).{0,60}(?:không|no) (?:nat|internet|outbound)|"
            r"(?:không|no) (?:nat|internet|outbound).{0,60}(?:không|no) (?:inbound|ingress)",
            current,
        ))
        connected = bool(re.search(
            r"\b(?:need|needs|require|requires|cần|muốn|dùng|qua|via|using)\s+"
            r"(?:nat|outbound|egress|internet(?: access| gateway)?)\b|"
            r"\binternet\s+(?:egress|outbound|access)\b|"
            r"kết nối ra (?:ngoài|internet)|truy cập ra ngoài",
            current,
        ))
        unclear = bool(re.search(r"chưa (?:rõ|chốt|biết)|cần xem", current))
        if access_answers and isolated and "bỏ" in current:
            public = False
        if public and no_public and ("trực tiếp" in current or "public subnet" in current):
            facts["access"] = "conflict"
        elif public and not no_public:
            facts["access"] = "public"
        elif connected:
            facts["access"] = "connected"
        elif unclear:
            facts["access"] = "ambiguous"
        elif isolated:
            facts["access"] = "isolated"
    return {"facts": facts, "unsupported": unsupported}
