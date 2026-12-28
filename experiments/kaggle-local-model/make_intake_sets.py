"""Author explicit paraphrase cases and freeze disjoint development/holdout sets.

Expected outcomes below are specified directly, without calling fixture_intake or
the implementation under test. Do not upload this authoring script to the model.
"""
import importlib.util
import json
from pathlib import Path
import random

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def generated(region, *, vpc=False, ec2=False, s3=False, versioning=False,
              network=None, subnets=None, instance=None, bucket=None):
    required, forbidden, attrs = [], [], {}
    for enabled, kinds in [(vpc or ec2, ['aws_vpc', 'aws_subnet']), (ec2, ['aws_instance']),
                           (s3, ['aws_s3_bucket']), (s3 and versioning, ['aws_s3_bucket_versioning'])]:
        (required if enabled else forbidden).extend(kinds)
    if network:
        attrs['aws_vpc.app.cidr_block'] = network
    for index, cidr in enumerate(subnets or [], 1):
        attrs[f'aws_subnet.isolated_{index}.cidr_block'] = cidr
    if instance:
        attrs['aws_instance.app.instance_type'] = instance
    if bucket:
        attrs['aws_s3_bucket.app.bucket'] = bucket
    return {'status': 'SUCCEEDED', 'provider_region': region, 'resource_types': required,
            'forbidden_resource_types': forbidden, 'attributes': attrs}


def clarification(*questions):
    return {'status': 'WAITING_FOR_INPUT', 'questions': list(questions)}


def refusal():
    return {'status': 'FAILED', 'error_code': 'UNSUPPORTED_REQUIREMENT'}


def authored(split):
    rows = []
    def add(task, prompt, expected, answers=None):
        number = len(rows) + 1
        rows.append({'id': f'INTAKE-{split.upper()}-{number:03}', 'case_code': f'INTAKE-{split.upper()}-{number:03}',
            'task': task, 'level': 'hard', 'category': 'manual-' + split, 'prompt': prompt,
            'answers': answers or [], 'expected': expected})
    if split == 'dev':
        add('generate', 'I need one isolated EC2 t3.small in Oregon; no inbound traffic and no NAT.',
            generated('us-west-2', ec2=True, instance='t3.small'))
        add('generate', 'Chỉ tạo S3 riêng tư tại Ireland; không tạo EC2, không bật versioning.',
            generated('eu-west-1', s3=True))
        add('generate', 'Mạng VPC 10.73.0.0/16 ở Tokyo, subnet 10.73.6.0/24. Không cần máy chủ.',
            generated('ap-northeast-1', vpc=True, network='10.73.0.0/16', subnets=['10.73.6.0/24']))
        add('generate', 'S3 private tại Frankfurt, bucket tên audit-snapshots-2026, bật versioning.',
            generated('eu-central-1', s3=True, versioning=True, bucket='audit-snapshots-2026'))
        add('generate', 'Create private S3 in Tokyo with versioning disabled. No lifecycle, no SSE-KMS.',
            generated('ap-northeast-1', s3=True))
        add('generate', 'Tạo S3 private ở Singapore.', generated('us-east-1', s3=True),
            [{'question_id': 'region', 'value': 'Tokyo'}, {'question_id': 'region', 'value': 'us-east-1'}])
        add('generate', 'Create an isolated EC2 t3.medium and private S3 in Frankfurt. Enable S3 versioning.',
            generated('eu-central-1', ec2=True, s3=True, versioning=True, instance='t3.medium'))
        add('generate', 'Private S3 in Ireland. Staff must recover objects accidentally overwritten; no lifecycle requested.',
            generated('eu-west-1', s3=True, versioning=True))
        add('clarify', 'Tạo S3 private, bật versioning.', clarification('region'))
        add('clarify', 'EC2 t3.small trong private subnet ở Singapore.', clarification('ec2_access'))
        add('clarify', 'Tạo VPC 10.0.0.0/12 tại Ireland.', clarification('vpc_cidr'))
        add('clarify', 'VPC 10.74.0.0/16, subnet 10.90.1.0/24 ở Tokyo.', clarification('subnet_cidr_outside_vpc'))
        add('clarify', 'EC2 t3.micro cần truy cập trực tiếp nhưng không public IP ở Oregon.', clarification('public_ip_conflict'))
        add('clarify', 'Tôi chưa chọn loại tài nguyên cần tạo, hãy hỏi tôi trước.', clarification('workload'))
        add('clarify', 'Create isolated EC2 in VPC 10.75.0.0/16, subnets 10.75.1.0/24 and 10.75.2.0/24 in Frankfurt.',
            clarification('ec2_subnet'))
        add('clarify', 'Private S3 in Singapore.', clarification('region'),
            [{'question_id': 'region', 'value': 'Chưa quyết định region'}])
        add('reject', 'S3 private tại Ireland; phải giữ file 45 ngày rồi chuyển sang Glacier.', refusal())
        add('reject', 'Tạo RDS private và S3 ở Tokyo.', refusal())
        add('reject', 'Create two isolated EC2 in Oregon.', refusal())
        add('reject', 'Tạo bucket S3 công khai ở Frankfurt.', refusal())
        add('reject', 'EC2 trong VPC hiện có ở Ireland.', refusal())
        add('reject', 'S3 private ở Tokyo, mã hóa SSE-KMS.', refusal())
        add('reject', 'Create an EC2 t3.medium in Singapore; it needs Internet egress.', refusal())
        add('reject', 'S3 ở Oregon, cần lifecycle và cam kết uptime 99.99%.', refusal())
    else:
        # Written and frozen before running development; do not tune against these.
        add('generate', 'Ở Ireland, cấp một EC2 t3.medium cô lập hoàn toàn, không inbound, không NAT.',
            generated('eu-west-1', ec2=True, instance='t3.medium'))
        add('generate', 'Provision private S3 in Oregon; explicitly disable versioning.', generated('us-west-2', s3=True))
        add('generate', 'Tokyo: một VPC CIDR 10.86.0.0/16; subnet 10.86.7.0/24; EC2 t3.small cô lập.',
            generated('ap-northeast-1', ec2=True, network='10.86.0.0/16', subnets=['10.86.7.0/24'], instance='t3.small'))
        add('generate', 'Private S3 in Frankfurt; bucket named compliance-archive-2026. Versioning enabled.',
            generated('eu-central-1', s3=True, versioning=True, bucket='compliance-archive-2026'))
        add('generate', 'Chỉ cần một bucket S3 ở Singapore, không có VPC hay EC2, không cần retention.',
            generated('ap-southeast-1', s3=True))
        add('generate', 'A private S3 bucket for EC2 documentation in Ireland. Do not provision EC2.',
            generated('eu-west-1', s3=True))
        add('generate', 'S3 private ở Tokyo.', generated('eu-central-1', s3=True),
            [{'question_id': 'region', 'value': 'Oregon'}, {'question_id': 'region', 'value': 'Frankfurt'}])
        add('generate', 'VPC 10.87.0.0/16 tại Oregon, subnet 10.87.1.0/24 và 10.87.2.0/24; EC2 t3.micro cô lập.',
            generated('us-west-2', ec2=True, network='10.87.0.0/16',
                      subnets=['10.87.1.0/24', '10.87.2.0/24'], instance='t3.micro'),
            [{'question_id': 'ec2_subnet', 'value': '10.87.2.0/24'}])
        rows[-1]['expected']['attributes']['aws_instance.app.subnet_id'] = '${aws_subnet.isolated_2.id}'
        add('generate', 'Create private S3 in N. Virginia. Files accidentally deleted must be recoverable.',
            generated('us-east-1', s3=True, versioning=True))
        add('generate', 'S3 riêng tư tại Singapore, không cần lifecycle, không dùng KMS; bật versioning.',
            generated('ap-southeast-1', s3=True, versioning=True))
        add('generate', 'Create private S3 and one isolated EC2 t3.small in Tokyo.',
            generated('ap-northeast-1', ec2=True, s3=True, instance='t3.small'))
        add('generate', 'VPC CIDR 10.88.0.0/16 ở Frankfurt.',
            generated('eu-central-1', vpc=True, network='10.88.0.0/16'))
        add('clarify', 'Một bucket S3 private để lưu ảnh, không cần versioning.', clarification('region'))
        add('clarify', 'Provision EC2 t3.medium in a private subnet in Ireland.', clarification('ec2_access'))
        add('clarify', 'VPC CIDR 10.0.0.0/12 ở Oregon.', clarification('vpc_cidr'))
        add('clarify', 'VPC 10.89.0.0/16, subnet 10.90.0.0/24 tại Frankfurt.', clarification('subnet_cidr_outside_vpc'))
        add('clarify', 'Isolated EC2 in VPC 10.91.0.0/16, subnets 10.91.1.0/24 and 10.91.2.0/24 in Tokyo.',
            clarification('ec2_subnet'))
        add('clarify', 'EC2 ở Singapore cần truy cập trực tiếp, cấm gán public IP.', clarification('public_ip_conflict'))
        add('clarify', 'Tạo S3.', clarification('region'))
        add('clarify', 'I have not chosen what infrastructure to create.', clarification('workload'))
        add('reject', 'Private S3 in Frankfurt with object lock retention.', refusal())
        add('reject', 'Tạo S3 công khai ở Singapore, không dùng private bucket.', refusal())
        add('reject', 'Create Lambda in Ireland.', refusal())
        add('reject', 'Three isolated EC2 t3.micro in Tokyo.', refusal())
        add('reject', 'S3 private ở Oregon, giữ file 90 ngày rồi tự xóa.', refusal())
        add('reject', 'Tạo EC2 trong existing VPC ở Frankfurt.', refusal())
        add('reject', 'Create private S3 in Singapore with SSE-KMS encryption.', refusal())
        add('reject', 'Tạo EC2 t3.small ở Tokyo, cần NAT.', refusal())
        add('reject', 'S3 tại Ireland, bảo đảm multi-AZ HA và uptime 99.99%.', refusal())
        add('reject', 'Private S3 in Tokyo with a hard budget of $5 per month.', refusal())
    return rows


def build_sets():
    spec = importlib.util.spec_from_file_location('prepare_selection', HERE / 'prepare.py')
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    corpus = json.loads((ROOT / 'eval/system-1000.json').read_text())
    pilot = prepare.select_cases(corpus)
    excluded = {case['id'] for case in pilot}
    remaining = [case for case in corpus if case['id'] not in excluded]
    internal_holdout = prepare.select_cases(remaining, seed=20261214)
    excluded.update(case['id'] for case in internal_holdout)
    internal_holdout += prepare.select_cases([case for case in remaining if case['id'] not in excluded], seed=20261215)
    return pilot + authored('dev'), internal_holdout + authored('hold')


if __name__ == '__main__':
    dev, hold = build_sets()
    for name, cases in [('intake-dev', dev), ('intake-holdout', hold)]:
        path = ROOT / 'eval' / (name + '.json')
        path.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + '\n')
        print(name, len(cases))
