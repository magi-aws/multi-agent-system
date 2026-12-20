"""Agent-authored, explicitly annotated examples for a readable evaluation preview."""

from copy import deepcopy

from supervision import REGIONS, assignment, finish_assignment

CASES = (
    ("bridge-isolated_vpc-terraform", "en", "complete_request"),
    ("bridge-private_versioned_bucket-cloudformation", "vi", "complete_request"),
    ("bridge-isolated_vpc-terraform", "vi", "missing_detail"),
    ("bridge-isolated_vpc-cloudformation", "en", "contradiction"),
    ("bridge-private_versioned_bucket-terraform", "vi", "correction"),
    ("bridge-private_versioned_bucket-cloudformation", "en", "short_followup"),
    ("bridge-private_versioned_bucket-terraform", "vi", "code_edit"),
    ("bridge-isolated_vpc-cloudformation", "en", "assistant_proposal"),
)


def body(kind, language):
    if kind == "vpc" and language == "en":
        pieces = {
            "type": "Create one VPC with logical ID Vpc",
            "cidr_block": "CIDR 10.42.0.0/16",
            "enable_dns_support": "enable DNS resolution",
            "enable_dns_hostnames": "enable DNS hostnames",
        }
    elif kind == "vpc":
        pieces = {
            "type": "Tạo một VPC có logical ID Vpc",
            "cidr_block": "CIDR 10.42.0.0/16",
            "enable_dns_support": "bật DNS resolution",
            "enable_dns_hostnames": "bật DNS hostnames",
        }
    elif language == "en":
        pieces = {
            "type": "Create one S3 bucket with logical ID DataBucket",
            "name": "take the bucket name from the BucketName input parameter",
            "versioning": "enable versioning",
            "encryption": "use SSE-S3 encryption with AES256",
            "block_public_access": "enable all four public-access blocks: BlockPublicAcls, IgnorePublicAcls, BlockPublicPolicy and RestrictPublicBuckets",
        }
    else:
        pieces = {
            "type": "Tạo một S3 bucket có logical ID DataBucket",
            "name": "lấy tên bucket từ tham số đầu vào BucketName",
            "versioning": "bật versioning",
            "encryption": "mã hóa SSE-S3 bằng AES256",
            "block_public_access": "bật cả bốn chặn public access: BlockPublicAcls, IgnorePublicAcls, BlockPublicPolicy và RestrictPublicBuckets",
        }
    text = "; ".join(pieces.values()) + "."
    paths = {"/resources/0/type": pieces["type"]}
    paths.update(
        {
            "/resources/0/properties/" + key: value
            for key, value in pieces.items()
            if key != "type"
        }
    )
    return text, paths


def preamble(planned, seed, language, region):
    vi = language == "vi"
    blueprint = planned["blueprint"]
    chosen = blueprint["output_format"] != "unspecified"
    fmt = "Terraform" if seed["source_format"] == "terraform" else "CloudFormation"
    scope = (
        ("một project Terraform hoàn chỉnh" if vi else "a complete Terraform project")
        if fmt == "Terraform"
        else (
            "một template CloudFormation hoàn chỉnh"
            if vi
            else "a complete CloudFormation template"
        )
    )
    if not chosen:
        scope = (
            "một project hạ tầng hoàn chỉnh"
            if vi
            else "a complete infrastructure project"
        )
    fixed = (
        "Vùng triển khai phải được chốt; không tự lấy mặc định"
        if vi
        else "The deployment region must be fixed; do not guess a default"
    )
    parameters = blueprint["constraints"]["parameter_policy"]["allowed_names"]
    if parameters:
        assert parameters == ["BucketName"]
        parameter_policy = (
            "Chỉ cho phép tham số BucketName do tôi cung cấp; không thêm tham số mới"
            if vi
            else "Only the BucketName input parameter supplied by me is allowed; introduce no new parameters"
        )
    else:
        parameter_policy = (
            "Không dùng tham số đầu vào và không thêm tham số mới"
            if vi
            else "Use no input parameters and introduce no new ones"
        )
    text = (
        ("Viết " if vi else "Build ")
        + scope
        + (" trên AWS. " if vi else " on AWS. ")
        + fixed
        + ". "
        + parameter_policy
        + "."
    )
    if region:
        text += (" Dùng vùng " if vi else " Use region ") + region + "."
    if not chosen:
        text += (
            " Tôi chưa chọn định dạng IaC."
            if vi
            else " I have not selected the IaC format."
        )
    paths = {
        "/cloud": "AWS",
        "/constraints/artifact_scope": scope,
        "/constraints/require_fixed_region": fixed,
        "/constraints/parameter_policy": parameter_policy,
    }
    if chosen:
        paths["/output_format"] = fmt
    if region:
        paths["/region"] = region
    return text, paths


def curate(seed, language, scenario):
    planned = assignment(seed, language, scenario)
    blueprint = planned["blueprint"]
    if scenario == "assistant_proposal":
        conversation = [
            {
                "role": "user",
                "content": "I am considering AWS for my project. Could you advise me?",
            },
            {
                "role": "assistant",
                "content": "One unconfirmed suggestion is to use a VPC (ec2.vpc).",
            },
            {
                "role": "user",
                "content": "Please explain it further. I have not chosen or approved that suggestion.",
            },
        ]
        paths = {"/cloud": "AWS"}
        note = "Only AWS is a user fact. The assistant VPC remains an unapproved proposal; workload and design are unknown."
    elif scenario == "code_edit":
        first, paths = preamble(planned, seed, language, blueprint["region"])
        adoption = "Dùng toàn bộ file đính kèm làm baseline mong muốn và giữ nguyên các thiết lập không liên quan"
        change = "Chỉ tắt versioning của bucket DataBucket, hiện đang bật"
        conversation = [
            {"role": "user", "content": first + " " + adoption + ". " + change + "."}
        ]
        paths.update(
            {
                "/constraints/baseline_adopted": adoption,
                "/resources/0/properties/versioning": change,
            }
        )
        # Curated exact property spans replace lexical first-match citations.
        # The same word "true" in another setting does not prove versioning.
        filename, code = next(iter(planned["input_files"].items()))
        lines = code.splitlines()
        public = "\n".join(
            line
            for line in lines
            if any(
                key in line
                for key in (
                    "block_public_acls",
                    "block_public_policy",
                    "ignore_public_acls",
                    "restrict_public_buckets",
                )
            )
        )
        anchors = {
            "type": 'resource "aws_s3_bucket" "DataBucket" {',
            "name": "bucket = var.BucketName",
            "versioning": 'status = "Enabled"',
            "encryption": 'sse_algorithm = "AES256"',
            "block_public_access": public,
        }
        for item in blueprint["evidence"]:
            field = item["path"].split("/")[-1]
            item["quote"] = anchors[field]
            assert item["source"] == "file:" + filename and item["quote"] in code
        note = "The attached file is explicitly adopted. Observed versioning is Enabled; desired versioning is disabled. Name parameter, AES256 and all four public-access blocks are preserved."
    else:
        region = blueprint["region"]
        if scenario == "correction":
            initial_region = next(
                candidate for candidate in REGIONS if candidate != region
            )
        elif scenario in {"missing_detail", "short_followup", "contradiction"}:
            initial_region = (
                None
                if scenario != "missing_detail" or planned["omitted_path"] == "/region"
                else region
            )
        else:
            initial_region = region
        first, paths = preamble(planned, seed, language, initial_region)
        content, resource_paths = body(
            "vpc" if "isolated_vpc" in seed["id"] else "bucket", language
        )
        paths.update(resource_paths)
        first += " " + content
        conversation = [{"role": "user", "content": first}]
        if scenario == "contradiction":
            before, after = blueprint["conflicts"][0]["values"]
            single = "Use exactly one fixed region for this single environment"
            conversation[0]["content"] += (
                f" {single}. Deploy that environment in {before}, and also deploy that same single-region environment in {after}. Both requirements remain; I have not decided which one to drop."
            )
            paths["/constraints/single_region"] = single
            note = "Both incompatible choices apply to the same single-region environment. Neither supersedes the other, so readiness is false."
        elif scenario == "correction":
            conversation.extend(
                [
                    {
                        "role": "assistant",
                        "content": "Đã ghi nhận các yêu cầu và vùng "
                        + initial_region
                        + ".",
                    },
                    {
                        "role": "user",
                        "content": "Sửa riêng yêu cầu về vùng thành "
                        + region
                        + ". Giữ nguyên các yêu cầu khác.",
                    },
                ]
            )
            paths["/region"] = region
            note = "The final user turn changes only the requested region. All bucket requirements remain from turn 0; this still creates a new project."
        elif scenario == "short_followup":
            conversation.extend(
                [
                    {
                        "role": "assistant",
                        "content": "Which AWS region should the template use?",
                    },
                    {"role": "user", "content": region},
                ]
            )
            paths["/region"] = region
            note = "The final short answer fills only the region asked about. Parameterized bucket name and all original settings remain."
        elif scenario == "missing_detail":
            note = (
                "The omitted field is "
                + planned["omitted_path"]
                + "; no answer is leaked. A blocking clarification is required."
            )
        else:
            note = "Every resource property, fixed region, target format, artifact scope and parameter policy is explicitly stated."
    quotes = {}
    for fact in planned["facts"]:
        text = (
            fact["value"] if fact["conflict_index"] is not None else paths[fact["path"]]
        )
        quotes[fact["id"]] = {"source": fact["required_source"], "quote": text}
    completed = finish_assignment(
        planned, {"conversation": conversation, "quotes": quotes}
    )
    row = {
        "id": seed["id"] + ":" + language + ":" + scenario,
        "seed_id": seed["id"],
        "family": seed["family"],
        "language": language,
        "scenario": scenario,
        "task": "intake",
        **completed,
        "construction_method": "agent_curated_preview_v1",
        "provenance": deepcopy(seed["provenance"]),
        "status": "PENDING_PREVIEW_DOUBLE_CHECK",
        "independent_human_review": False,
        "training_ready": False,
        "review_note": note,
    }
    return row


def records(seeds):
    by_id = {seed["id"]: seed for seed in seeds}
    return [
        curate(by_id[identifier], language, scenario)
        for identifier, language, scenario in CASES
    ]
