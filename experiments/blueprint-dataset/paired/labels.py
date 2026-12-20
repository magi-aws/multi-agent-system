"""Reviewed by creator against the pinned request and fragment, pending Agent B."""

# index position, missing variables, translation, context or implementation choices
pairs = [
    (
        7,
        "name",
        "Tạo nhóm log CloudWatch tên theo biến name, lưu đúng 30 ngày, đặt cả hai thẻ Name và Instance bằng biến name.",
        "Both tags and group name share one input.",
    ),
    (
        18,
        "region vpc_cidr tags vpc_name",
        "Tạo VPC với CIDR từ vpc_cidr, bật hỗ trợ DNS và tên máy DNS, gộp tags với Name lấy từ vpc_name. Dùng vùng theo biến region.",
        "Explicit Name wins merge collisions. Provider region is symbolic.",
    ),
    (
        32,
        "",
        "Tạo bảng DynamoDB odi-tf-state-lock với khóa chính LockID kiểu chuỗi, cấp 20 đơn vị đọc và 20 đơn vị ghi, bật stream ghi cả ảnh mới và cũ.",
        "Provisioned, string partition key, both stream images.",
    ),
    (
        36,
        "table_name environment partition_key_name partition_key_type",
        "Tạo bảng DynamoDB tên project1-serverless-[table_name]-[environment], tính phí theo nhu cầu, tên và kiểu khóa phân vùng lấy từ các biến.",
        "Parameter names for key fields are bindings. S/N/B required at deployment.",
    ),
    (
        44,
        "",
        "Tạo VPC tên preferealty-vpc, CIDR 10.0.0.0/16, bật hỗ trợ DNS và tên máy DNS, dùng tenancy mặc định.",
        "Name is a tag, default tenancy explicit.",
    ),
    (
        46,
        "cluster_name name cloudwatch_logs_retention cloudwatch_logs_export",
        "Tạo nhóm log CloudWatch tên /ecs/<cluster_name>/<name>, cho phép cấu hình số ngày lưu và dùng thẻ ExportToS3 nhận giá trị logic để chỉ định có xuất log sang S3 hay không.",
        "Boolean input coerced to AWS tag string. No export job requested.",
    ),
    (
        50,
        "",
        "Tạo một EC2 t2.micro ở us-west-2 với AMI máy chủ Ubuntu 20.04 LTS Focal Fossa 64 bit mới nhất của Canonical, gắn thẻ Name là HelloWorld.",
        "Canonical owner and amd64 HVM SSD filter are lookup bindings. Replace legacy provider pin. AMI availability untested.",
    ),
    (
        6,
        "",
        "Tạo VPC tại ap-south-1 với CIDR 10.0.0.0/16 và thẻ tên theo môi trường kèm -vpc (mặc định dev-vpc). Lưu state Terraform ở bucket S3 dev-ops-state-manupa cùng vùng với key vpc/terraform.tfstate.",
        "Backend only, no bucket creation. Inline requested CIDR instead of optional override. Retain environment default.",
    ),
]
scenarios = {
    "complete": (False, []),
    "translation": (True, []),
    "missing": (
        False,
        [
            "Also expose its ID as a Terraform output. I must choose the exact output name before generation."
        ],
    ),
    "conflict": (
        True,
        [
            "Xuất ID tài nguyên bằng đúng một output tên infra_id.",
            "Đồng thời bắt buộc output duy nhất đó mang tên object_id, cả hai yêu cầu đều có hiệu lực.",
        ],
    ),
    "correction": (
        False,
        [
            "Also output its ID as old_id.",
            "Correction: replace old_id with infra_id. Keep everything else.",
        ],
    ),
    "followup": (
        True,
        [
            "Thêm output cho ID tài nguyên, tên do tôi chọn.",
            "Bạn muốn đặt tên output là gì?",
            "infra_id",
        ],
    ),
    "proposal": (
        True,
        [
            "Thêm output cho ID tài nguyên. Phải chờ tôi duyệt tên trước khi viết mã.",
            "Tôi đề xuất tên infra_id.",
        ],
    ),
    "edit": (
        False,
        [
            "Keep the attached AWS Terraform configuration intact. Add only an output named infra_id for the managed resource ID."
        ],
    ),
}
