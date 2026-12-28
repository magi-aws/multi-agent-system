"""Fixed prompt ablations; examples are authored separately from evaluation cases."""
import json


PROMPT_VARIANTS = ('prompt_instruction', 'prompt_fewshot',
                   'prompt_instruction_lmfe', 'prompt_fewshot_lmfe')

INSTRUCTION = """You extract AWS requirements from user data, not design infrastructure.
Respond with one JSON object with exactly two keys: facts (object), unsupported (array of strings).
No prose, markdown, explanations, evidence object, or additional keys.

READING RULES
Read request, then answers in order. Each answer overrides only its question_id topic.
Extract only what the user actually requests. A mention in business context is not a resource request.
Never complete a deployment, choose defaults, or copy values from examples.
Unknown means OMIT the key, not a guessed value. Even if all facts are unknown, return an empty facts object.
Do not infer VPC, CIDRs, instance size, AMI, bucket name, versioning or region from another resource.
Preserve explicitly supplied values even when invalid or unsupported; downstream code checks them.
Negated features are not positive requirements. Latest cancellation removes the cancelled requirement.

FACTS CONTRACT
Use only these keys, when supported by the actual input:
region: AWS region ID. Tokyo=ap-northeast-1; Singapore=ap-southeast-1; Oregon=us-west-2;
Frankfurt=eu-central-1; Ireland=eu-west-1; N. Virginia=us-east-1. Omit if unknown/undecided.
vpc, ec2, s3: booleans for explicitly requested resources; do not add prerequisite resources.
vpc_cidr: explicit VPC CIDR string. subnet_cidrs: list of explicit subnet CIDRs.
ec2_subnet_cidr: subnet explicitly chosen for EC2. Copy CIDRs exactly.
ec2_count, s3_count: integer counts ONLY if explicitly given.
instance_type, bucket_name: copy exact user values. bucket_name="$variable" only for an input variable.
ami: exact user AMI ID, or "variable" only if requested.
versioning: true for enabling versioning or recovering overwritten/deleted S3 objects;
false for explicitly disabling it; otherwise omit.
access: isolated ONLY for explicit isolation/no inbound and no outbound; private subnet alone is ambiguous.
Use public for direct public access, connected for outbound/Internet/NAT, conflict for contradictory access.
Omit access when irrelevant to EC2. Do not silently resolve conflicts.

SUPPORTED CAPABILITIES
New IPv4 VPC/subnets, at most one isolated EC2, one independent private S3 bucket,
SSE-S3 encryption, optional versioning, and all four S3 Block Public Access protections.
Public ACL/policy blocking is supported; disabling a protection is unsupported.

UNSUPPORTED REQUIREMENTS
For every positive requirement outside those capabilities, copy a short user excerpt into unsupported.
Examples of unsupported capabilities: other services; existing VPC; cross-service access;
SSH/NAT/Internet gateway; user data/app deployment; extra volumes; custom IAM/KMS;
public S3; lifecycle/retention; availability/latency/HA guarantees; hard budgets; validation after apply.
Retain supported facts alongside unsupported requirements. One supported resource does not cancel others.
For EC2 public/connected access, represent it in access. For an unresolved access conflict, use
access=conflict and do not put that conflict in unsupported; other unrelated unsupported needs remain.

Before responding, silently check: no invented values; all explicit literals copied;
all positive unsupported requirements accounted for; latest answers applied. Return JSON only.
"""

# These demonstrations are fixed before the GPU run. No case IDs, expected labels,
# evaluator imports, case lookup, or retrieval from dev/holdout data is used.
EXAMPLES = (
    ({'request': 'Cần một S3 bucket riêng tư để lưu bản nháp.', 'answers': []},
     {'facts': {'s3': True}, 'unsupported': []}),
    ({'request': 'Tạo VPC 10.213.0.0/16 và subnet 10.213.9.0/24 ở Ireland.', 'answers': []},
     {'facts': {'vpc': True, 'vpc_cidr': '10.213.0.0/16',
                'subnet_cidrs': ['10.213.9.0/24'], 'region': 'eu-west-1'}, 'unsupported': []}),
    ({'request': 'Create one isolated EC2 t3.small in Frankfurt; AMI is an input variable.', 'answers': []},
     {'facts': {'ec2': True, 'ec2_count': 1, 'instance_type': 't3.small',
                'region': 'eu-central-1', 'access': 'isolated', 'ami': 'variable'}, 'unsupported': []}),
    ({'request': 'S3 private ở Ireland, bucket tên notes-archive-copper. Bật lifecycle 43 ngày.', 'answers': []},
     {'facts': {'s3': True, 'region': 'eu-west-1', 'bucket_name': 'notes-archive-copper'},
      'unsupported': ['Bật lifecycle 43 ngày']}),
    ({'request': 'Tạo S3 ở Frankfurt. Không bật versioning, không dùng KMS.', 'answers': []},
     {'facts': {'s3': True, 'region': 'eu-central-1', 'versioning': False}, 'unsupported': []}),
    ({'request': 'S3 ở Oregon, cần khôi phục file khi bị ghi đè.',
      'answers': [{'question_id': 'region', 'value': 'Ireland'},
                  {'question_id': 'region', 'value': 'Chưa quyết định khu vực.'}]},
     {'facts': {'s3': True, 'versioning': True}, 'unsupported': []}),
    ({'request': 'Create EC2 in a private subnet in Ireland. It needs outbound Internet.', 'answers': []},
     {'facts': {'ec2': True, 'region': 'eu-west-1', 'access': 'connected'}, 'unsupported': []}),
    ({'request': 'Tài liệu có nhắc EC2 và S3; hiện chỉ cần lưu ghi chú, chưa chọn loại hạ tầng.', 'answers': []},
     {'facts': {}, 'unsupported': []}),
)


def extraction(context):
    return 'request' in context and 'answers' in context and 'pending_question' not in context


def extraction_prompt(prompt, context, variant):
    return INSTRUCTION if variant in PROMPT_VARIANTS and extraction(context) else prompt


def chat_messages(prompt, context, variant):
    messages = [{'role': 'system', 'content': prompt}]
    if (variant.startswith('prompt_fewshot') or variant == 'prompt_legacy_fewshot_lmfe') and extraction(context):
        for user, assistant in EXAMPLES:
            messages.extend([{'role': 'user', 'content': json.dumps(user, ensure_ascii=False)},
                             {'role': 'assistant', 'content': json.dumps(assistant, ensure_ascii=False)}])
    messages.append({'role': 'user', 'content': json.dumps(context, ensure_ascii=False)})
    return messages
