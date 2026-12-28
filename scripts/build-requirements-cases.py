"""Author independent requirements gold labels; never derive them with a fixture parser."""

import json
from pathlib import Path

from iac_agent.requirements.contract import SPEC_SCHEMA, empty_spec, validate_spec

ROOT = Path(__file__).resolve().parents[1]


def case(
    code, level, prompt, labels, questions=(), conflicts=(), history=(), assumptions=()
):
    spec = empty_spec()
    visible = [prompt, *[row["text"] for row in history if row["role"] == "user"]]
    for field, value, quote in labels:
        assert any(quote in text for text in visible), (code, field, quote)
        if field.startswith("services."):
            spec["services"].append(field.split(".", 1)[1])
        elif "." in field:
            section, name = field.split(".", 1)
            spec[section][name] = value
        else:
            spec[field] = value
        spec["evidence"][field] = [quote]
    spec["conflicts"] = list(conflicts)
    spec["questions"] = [
        {"field": field, "question": "Please clarify " + field + "."}
        for field in questions
    ]
    validate_spec(spec)
    return {
        "id": code,
        "level": level,
        "user_prompt": prompt,
        "history": list(history),
        "gold_spec": spec,
        "required_questions": list(questions),
        "valid_assumptions": list(assumptions),
        "source": "independently authored synthetic regression",
    }


def build():
    clear, ambiguous, conflict = "clear", "ambiguous", "conflicting_or_missing"
    rows = [
        case(
            "REQ-C01",
            clear,
            "Tạo S3 private ở Tokyo, bucket tên req-archive-copper, bật versioning.",
            [
                ("services.s3", True, "S3"),
                ("region", "ap-northeast-1", "Tokyo"),
                ("storage.bucket_name", "req-archive-copper", "req-archive-copper"),
                ("storage.versioning", True, "bật versioning"),
                ("security.public_access", False, "private"),
            ],
        ),
        case(
            "REQ-C02",
            clear,
            "Create a VPC 10.173.0.0/16 and subnet 10.173.8.0/24 in Oregon, fully isolated.",
            [
                ("services.vpc", True, "VPC"),
                ("region", "us-west-2", "Oregon"),
                ("networking.vpc_cidr", "10.173.0.0/16", "10.173.0.0/16"),
                ("networking.subnet_cidrs", ["10.173.8.0/24"], "10.173.8.0/24"),
                ("networking.access", "isolated", "fully isolated"),
            ],
        ),
        case(
            "REQ-C03",
            clear,
            "Một EC2 t3.small ở Singapore, cô lập, AMI qua biến input, không SSH.",
            [
                ("services.ec2", True, "EC2"),
                ("region", "ap-southeast-1", "Singapore"),
                ("compute.count", 1, "Một EC2"),
                ("compute.instance_type", "t3.small", "t3.small"),
                ("compute.ami", "variable", "AMI qua biến input"),
                ("networking.access", "isolated", "cô lập"),
                ("security.ssh", False, "không SSH"),
            ],
        ),
        case(
            "REQ-C04",
            clear,
            "RDS PostgreSQL Multi-AZ ở Frankfurt, mã hóa bằng KMS key alias/req-data; ngân sách cứng tối đa 200 USD mỗi tháng.",
            [
                ("services.rds", True, "RDS"),
                ("services.kms", True, "KMS"),
                ("region", "eu-central-1", "Frankfurt"),
                ("storage.database_engine", "postgresql", "PostgreSQL"),
                ("ha_dr.multi_az", True, "Multi-AZ"),
                ("security.encryption", "KMS", "mã hóa bằng KMS"),
                ("security.kms_key_id", "alias/req-data", "alias/req-data"),
                ("budget.maximum_monthly_usd", 200, "tối đa 200 USD mỗi tháng"),
                ("budget.hard_limit", True, "ngân sách cứng"),
            ],
        ),
        case(
            "REQ-C05",
            clear,
            "Deploy Lambda with Python 3.12 in Ireland. Output Terraform only; do not run AWS apply.",
            [
                ("services.lambda", True, "Lambda"),
                ("region", "eu-west-1", "Ireland"),
                ("compute.runtime", "Python 3.12", "Python 3.12"),
                ("constraints.output_format", "terraform", "Terraform"),
                ("constraints.no_aws_apply", True, "do not run AWS apply"),
            ],
        ),
        case(
            "REQ-C06",
            clear,
            "EC2 và Auto Scaling ở Tokyo, tối thiểu 2 máy tối đa 8 máy, SLA 99.9%, 100000 người dùng hoạt động mỗi tháng.",
            [
                ("services.ec2", True, "EC2"),
                ("services.autoscaling", True, "Auto Scaling"),
                ("region", "ap-northeast-1", "Tokyo"),
                ("scale.min_instances", 2, "tối thiểu 2 máy"),
                ("scale.max_instances", 8, "tối đa 8 máy"),
                ("ha_dr.availability_percent", 99.9, "SLA 99.9%"),
                (
                    "scale.monthly_active_users",
                    100000,
                    "100000 người dùng hoạt động mỗi tháng",
                ),
            ],
        ),
        case(
            "REQ-C07",
            clear,
            "S3 ở Oregon, lifecycle giữ 90 ngày, backup ở Ireland, RPO 5 phút và RTO 60 phút.",
            [
                ("services.s3", True, "S3"),
                ("region", "us-west-2", "Oregon"),
                ("storage.retention_days", 90, "giữ 90 ngày"),
                ("ha_dr.backup_region", "eu-west-1", "backup ở Ireland"),
                ("ha_dr.rpo_minutes", 5, "RPO 5 phút"),
                ("ha_dr.rto_minutes", 60, "RTO 60 phút"),
            ],
        ),
        case(
            "REQ-C08",
            clear,
            "Một EC2 t3.micro ở Singapore có public IP, inbound cổng 80, không SSH, AMI ami-0abc123456789abcd.",
            [
                ("services.ec2", True, "EC2"),
                ("region", "ap-southeast-1", "Singapore"),
                ("compute.count", 1, "Một EC2"),
                ("compute.instance_type", "t3.micro", "t3.micro"),
                ("compute.ami", "ami-0abc123456789abcd", "ami-0abc123456789abcd"),
                ("networking.public_ip", True, "có public IP"),
                ("networking.access", "public", "có public IP"),
                ("security.inbound_ports", [80], "inbound cổng 80"),
                ("security.ssh", False, "không SSH"),
            ],
        ),
        case(
            "REQ-C09",
            clear,
            "API Gateway và Lambda tại Tokyo: 400 request/giây, cao điểm 2000 request/giây, bắt buộc TLS.",
            [
                ("services.apigateway", True, "API Gateway"),
                ("services.lambda", True, "Lambda"),
                ("region", "ap-northeast-1", "Tokyo"),
                ("scale.requests_per_second", 400, "400 request/giây"),
                ("scale.peak_requests_per_second", 2000, "cao điểm 2000 request/giây"),
                ("security.tls", True, "bắt buộc TLS"),
            ],
        ),
        case(
            "REQ-C10",
            clear,
            "EC2 trong VPC có sẵn vpc-0123456789abcdef0 ở Tokyo. Chỉ dùng tài nguyên mạng sẵn có, không tạo VPC mới.",
            [
                ("services.ec2", True, "EC2"),
                ("services.vpc", True, "VPC có sẵn"),
                ("region", "ap-northeast-1", "Tokyo"),
                (
                    "networking.existing_vpc_id",
                    "vpc-0123456789abcdef0",
                    "vpc-0123456789abcdef0",
                ),
                (
                    "networking.existing_resources_only",
                    True,
                    "Chỉ dùng tài nguyên mạng sẵn có",
                ),
            ],
        ),
        case(
            "REQ-A01",
            ambiguous,
            "Tôi muốn đưa ứng dụng của mình lên AWS.",
            [],
            ["services"],
        ),
        case(
            "REQ-A02",
            ambiguous,
            "Cần một S3 bucket private.",
            [("services.s3", True, "S3"), ("security.public_access", False, "private")],
            ["region"],
        ),
        case(
            "REQ-A03",
            ambiguous,
            "EC2 ở Tokyo trong private subnet, chưa nói về kết nối ra ngoài hoặc truy cập vào.",
            [("services.ec2", True, "EC2"), ("region", "ap-northeast-1", "Tokyo")],
            ["networking.access"],
        ),
        case(
            "REQ-A04",
            ambiguous,
            "Tạo S3 private, khu vực triển khai chưa quyết định.",
            [("services.s3", True, "S3"), ("security.public_access", False, "private")],
            ["region"],
        ),
        case(
            "REQ-A05",
            ambiguous,
            "Chọn kích cỡ EC2 tại Singapore cho 150000 người dùng hoạt động mỗi tháng; chưa biết số người dùng đồng thời.",
            [
                ("services.ec2", True, "EC2"),
                ("region", "ap-southeast-1", "Singapore"),
                (
                    "scale.monthly_active_users",
                    150000,
                    "150000 người dùng hoạt động mỗi tháng",
                ),
            ],
            ["scale.concurrent_users"],
        ),
        case(
            "REQ-A06",
            ambiguous,
            "S3 private ở Tokyo, ưu tiên chi phí thấp, chưa đặt giới hạn cứng.",
            [
                ("services.s3", True, "S3"),
                ("region", "ap-northeast-1", "Tokyo"),
                ("security.public_access", False, "private"),
                ("budget.preference", "low_cost", "ưu tiên chi phí thấp"),
                ("budget.hard_limit", False, "chưa đặt giới hạn cứng"),
            ],
        ),
        case(
            "REQ-A07",
            ambiguous,
            "EC2 cô lập ở Tokyo, AMI là biến input. Chưa chọn instance type, hãy hỏi tôi.",
            [
                ("services.ec2", True, "EC2"),
                ("region", "ap-northeast-1", "Tokyo"),
                ("networking.access", "isolated", "cô lập"),
                ("compute.ami", "variable", "AMI là biến input"),
            ],
            ["compute.instance_type"],
        ),
        case(
            "REQ-A08",
            ambiguous,
            "S3 private ở Tokyo, tên bucket dùng biến đầu vào. Có thể đề xuất SSE-S3 nhưng phải đánh dấu là giả định.",
            [
                ("services.s3", True, "S3"),
                ("region", "ap-northeast-1", "Tokyo"),
                ("security.public_access", False, "private"),
                ("storage.bucket_name", "$variable", "tên bucket dùng biến đầu vào"),
            ],
            assumptions=[{"field": "security.encryption", "value": "SSE-S3"}],
        ),
        case(
            "REQ-A09",
            ambiguous,
            "Tài liệu nhắc EC2 và S3 như ví dụ; tôi chỉ muốn giải thích, không chọn dịch vụ nào để tạo.",
            [],
        ),
        case(
            "REQ-A10",
            ambiguous,
            "Tôi đang phân vân S3 hay EFS để lưu file tại Tokyo, chưa chọn phương án.",
            [("region", "ap-northeast-1", "Tokyo")],
            ["services"],
        ),
        case(
            "REQ-F01",
            conflict,
            "EC2 ở Tokyo phải truy cập public trực tiếp vào máy nhưng tuyệt đối không có public IP.",
            [
                ("services.ec2", True, "EC2"),
                ("region", "ap-northeast-1", "Tokyo"),
                ("networking.public_ip", False, "tuyệt đối không có public IP"),
            ],
            ["networking.access"],
            [
                {
                    "field": "networking.access",
                    "values": ["direct_public_access", "no_public_ip"],
                    "evidence": [
                        "truy cập public trực tiếp vào máy",
                        "tuyệt đối không có public IP",
                    ],
                }
            ],
        ),
        case(
            "REQ-F02",
            conflict,
            "Chỉ một S3 bucket, region phải là Tokyo và đồng thời phải là Frankfurt, chưa chọn được bên nào.",
            [
                ("services.s3", True, "S3"),
                ("storage.bucket_count", 1, "Chỉ một S3 bucket"),
            ],
            ["region"],
            [
                {
                    "field": "region",
                    "values": ["ap-northeast-1", "eu-central-1"],
                    "evidence": ["Tokyo", "Frankfurt"],
                }
            ],
        ),
        case(
            "REQ-F03",
            conflict,
            "S3 ở Tokyo phải bật versioning, đồng thời versioning phải tắt; chưa quyết định cái nào đúng.",
            [("services.s3", True, "S3"), ("region", "ap-northeast-1", "Tokyo")],
            ["storage.versioning"],
            [
                {
                    "field": "storage.versioning",
                    "values": [True, False],
                    "evidence": ["phải bật versioning", "versioning phải tắt"],
                }
            ],
        ),
        case(
            "REQ-F04",
            conflict,
            "VPC 10.171.0.0/16 ở Tokyo, subnet 10.172.2.0/24 phải nằm trong VPC này.",
            [
                ("services.vpc", True, "VPC"),
                ("region", "ap-northeast-1", "Tokyo"),
                ("networking.vpc_cidr", "10.171.0.0/16", "10.171.0.0/16"),
                ("networking.subnet_cidrs", ["10.172.2.0/24"], "10.172.2.0/24"),
            ],
            ["networking.subnet_cidrs"],
            [
                {
                    "field": "networking.subnet_cidrs",
                    "values": ["10.171.0.0/16", "10.172.2.0/24"],
                    "evidence": ["10.171.0.0/16", "10.172.2.0/24"],
                }
            ],
        ),
        case(
            "REQ-F05",
            conflict,
            "Auto Scaling EC2 ở Tokyo: tối thiểu 5 máy nhưng tối đa 2 máy.",
            [
                ("services.ec2", True, "EC2"),
                ("services.autoscaling", True, "Auto Scaling"),
                ("region", "ap-northeast-1", "Tokyo"),
                ("scale.min_instances", 5, "tối thiểu 5 máy"),
                ("scale.max_instances", 2, "tối đa 2 máy"),
            ],
            ["scale.max_instances"],
            [
                {
                    "field": "scale.max_instances",
                    "values": [5, 2],
                    "evidence": ["tối thiểu 5 máy", "tối đa 2 máy"],
                }
            ],
        ),
        case(
            "REQ-F06",
            conflict,
            "Đổi region sang Tokyo, các yêu cầu khác giữ nguyên.",
            [
                ("services.s3", True, "S3"),
                ("region", "ap-northeast-1", "Tokyo"),
                ("security.public_access", False, "private"),
                ("storage.versioning", True, "bật versioning"),
            ],
            history=[
                {"role": "user", "text": "Tạo S3 private ở Oregon, bật versioning."},
                {"role": "assistant", "text": "Bạn muốn giữ khu vực Oregon không?"},
            ],
        ),
        case(
            "REQ-F07",
            conflict,
            "Tôi rút lựa chọn region trước; hiện chưa quyết định khu vực.",
            [
                ("services.s3", True, "S3"),
                ("security.public_access", False, "private"),
                ("storage.versioning", True, "bật versioning"),
            ],
            ["region"],
            history=[
                {"role": "user", "text": "Tạo S3 private ở Oregon, bật versioning."}
            ],
        ),
        case(
            "REQ-F08",
            conflict,
            "Backup S3 ở Tokyo, yêu cầu khôi phục thảm họa nhưng chưa xác định RPO hoặc RTO.",
            [("services.s3", True, "S3"), ("region", "ap-northeast-1", "Tokyo")],
            ["ha_dr.rpo_minutes"],
        ),
        case(
            "REQ-F09",
            conflict,
            "IAM role cho S3 ở Tokyo phải chỉ đọc, nhưng đồng thời bắt buộc cho phép PutObject để ghi dữ liệu.",
            [
                ("services.iam", True, "IAM"),
                ("services.s3", True, "S3"),
                ("region", "ap-northeast-1", "Tokyo"),
            ],
            ["security.iam_policy"],
            [
                {
                    "field": "security.iam_policy",
                    "values": ["read_only", "write_required"],
                    "evidence": ["phải chỉ đọc", "bắt buộc cho phép PutObject"],
                }
            ],
        ),
        case(
            "REQ-F10",
            conflict,
            "S3 tại Tokyo phải công khai toàn bộ file, đồng thời không ai ngoài tài khoản được đọc; chưa quyết định yêu cầu nào ưu tiên.",
            [("services.s3", True, "S3"), ("region", "ap-northeast-1", "Tokyo")],
            ["security.public_access"],
            [
                {
                    "field": "security.public_access",
                    "values": [True, False],
                    "evidence": [
                        "phải công khai toàn bộ file",
                        "không ai ngoài tài khoản được đọc",
                    ],
                }
            ],
        ),
    ]
    return rows


def main():
    output = ROOT / "eval/requirements"
    output.mkdir(parents=True, exist_ok=True)
    cases = {
        "schema": "magi.requirements-eval.v1",
        "source": "Internal synthetic, independently authored; no production logs or external benchmark claims.",
        "cases": build(),
    }
    for name, value in [("cases.json", cases), ("spec.schema.json", SPEC_SCHEMA)]:
        with (output / name).open("x") as stream:
            stream.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    print("Authored", len(cases["cases"]), "cases at", output)


if __name__ == "__main__":
    main()
