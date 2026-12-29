"""Catalog-owned choices. Only a marked option can be applied automatically."""

import re

from .catalog import REGIONS

# Whole-message match on normalized text: a question or a named value never counts as delegation.
UNSURE = (r"(?:(?:minh|toi|em) )?(?:(?:khong|ko|k|hong|chua) (?:biet|ro|ranh)(?: (?:nua|lam|luon|gi))*"
          r"|i (?:do not|don't|dont) know|(?:i'm |im |i am )?not sure|no idea)")
DELEGATE = (r"(?:thoi )?(?:ban|app|he thong) (?:cu |tu )*(?:chon|quyet dinh)(?: (?:giup|ho|dai|dum|minh|toi|em|di|nha|nhe))*"
            r"|(?:thoi )?chon (?:giup|ho|dai|dum)(?: (?:minh|toi|em|di|nha|nhe))*"
            r"|(?:sao|cai nao|gi|the nao) cung (?:duoc|ok)(?: (?:het|nha|nhe))*"
            r"|tuy(?: (?:ban|app|he thong))?(?: (?:nha|nhe))?"
            r"|(?:you (?:decide|choose|pick)|choose for me|pick (?:one )?for me|up to you|whatever|any(?: is fine)?)"
            r"|(?:dung |use )?(?:mac dinh|(?:the )?default)")
CHOOSE = re.compile(rf"(?:{UNSURE})(?:[ ,.]+(?:{DELEGATE}))?|{DELEGATE}")
REST = re.compile(r"(?:dung )?mac dinh cho (?:tat ca |cac )?(?:phan|cau) con lai(?: (?:di|nha|nhe))?|(?:use )?(?:the )?defaults? for (?:the rest|everything else)")


def options(topic, vi, facts):
    def card(value, label, description, default=False):
        return dict(value=value, label=label, description=description, **({'recommended': True} if default else {}))

    if topic in ('region', 'website_region'):
        # Language is a proximity hint for Vietnamese. Otherwise use the
        # catalog's Singapore starting point, without inferring user location.
        return [
            card('Singapore', 'Singapore (ap-southeast-1)',
                 'Gần khách ở Việt Nam và Đông Nam Á.' if vi else 'Starting point near Southeast Asian visitors.', True),
            card('Tokyo', 'Tokyo (ap-northeast-1)', 'Gần khách ở Nhật Bản.' if vi else 'For visitors in Japan.'),
            card('Frankfurt', 'Frankfurt (eu-central-1)', 'Gần khách ở châu Âu.' if vi else 'For visitors in Europe.'),
            card('us-east-1', ('Bắc Virginia' if vi else 'Northern Virginia') + ' (us-east-1)',
                 'Gần khách miền Đông Hoa Kỳ.' if vi else 'For visitors in the eastern US.')][:3 if topic == 'website_region' else 4]
    if topic == 'website_application':
        return [
            card('Chưa xác định' if vi else 'Not identified yet', 'Chưa rõ' if vi else 'Still deciding',
                 'Chuẩn bị máy trước khi chọn ứng dụng.' if vi else 'Start without choosing an app yet.', True),
            card('Trang giới thiệu' if vi else 'Company website', 'Trang giới thiệu' if vi else 'Company website',
                 'Khách đọc thông tin về công ty.' if vi else 'Visitors read about your business.'),
            card('WordPress', 'Blog (WordPress)', 'Khi bạn dùng WordPress.' if vi else 'If you already use WordPress.')]
    if topic == 'website_delivery':
        return [
            card('Chuẩn bị server trước / prepare server', 'Chuẩn bị server trước' if vi else 'Prepare the server first',
                 'Cài web sau, mở HTTP công khai.' if vi else 'Install later on a public HTTP server.', True),
            card('Chạy public Docker image / container', 'Chạy gói có sẵn (Docker)' if vi else 'Run an existing package (Docker)',
                 'Khi có gói công khai và biết cổng.' if vi else 'If you know the public image and port.')]
    if topic == 'website_size':
        labels = (['Nhỏ, web ít khách', 'Vừa, cần thêm bộ nhớ', 'Lớn, ứng dụng nặng'] if vi else
                  ['Small, light traffic', 'Medium, more memory', 'Large, demanding apps'])
        sizes = [('Nhỏ / small', 't3.micro', 1), ('Cân bằng / balanced', 't3.small', 2),
                 ('Lớn hơn / larger', 't3.medium', 4)]
        return [card(f'{value} ({kind})', f'{label} ({kind})', f'2 vCPU · {memory} GiB RAM', memory == 1)
                for (value, kind, memory), label in zip(sizes, labels)]
    if topic == 'workload':
        return [
            card('S3', 'Lưu tệp riêng tư (S3)' if vi else 'Private storage (S3)',
                 'Lưu bản sao hoặc tài liệu.' if vi else 'Keep backups or documents.', True),
            card('VPC', 'Mạng riêng (VPC)' if vi else 'Private network (VPC)',
                 'Tách mạng cho dự án.' if vi else 'Separate your project network.'),
            card('EC2', 'Máy chủ riêng (EC2)' if vi else 'Private server (EC2)',
                 'Chạy phần mềm nội bộ.' if vi else 'Run internal software.')]
    if topic in ('ec2_access', 'public_ip_conflict'):
        # Only isolation is supported. Never silently resolve conflicting instructions.
        return [card('Máy cô lập, không inbound, không NAT',
                     'Máy cô lập (EC2)' if vi else 'Isolated server (EC2)',
                     'Không nhận kết nối hoặc ra Internet.' if vi else 'No incoming connections or internet access.',
                     topic == 'ec2_access')]
    if topic == 'vpc_cidr' and not facts.get('subnet_cidrs'):
        return [card(cidr, ('Mạng riêng' if vi else 'Private network') + f' ({cidr})',
                     'Chỉ chọn nếu không trùng mạng đang dùng.' if vi else 'Use if it does not overlap existing networks.')
                for cidr in ('10.42.0.0/16', '172.20.0.0/16')]
    if topic == 'ec2_subnet':
        return [card(cidr, f"{'Mạng con' if vi else 'Subnet'} {i+1} ({cidr})",
                     'Đặt máy cùng các tài nguyên trong dải này.' if vi else 'Place the server with resources in this range.',
                     i == 0 and not facts.get('ec2_subnet_cidr'))
                for i, cidr in enumerate(facts.get('subnet_cidrs', []))]
    return []


def resolve_answer(question, text):
    from .websites.intake import normalized
    command = normalized(text).strip(' .!?')
    rest = bool(REST.fullmatch(command))
    if not rest and not CHOOSE.fullmatch(command):
        return {'question_id': question['id'], 'value': text}
    for option in question.get('options', []):
        if option.get('recommended'):
            return {'question_id': question['id'], 'value': option['value'], 'default': True, 'rest': rest}
    return None


def apply_defaults(facts, answers):
    # An extractor cannot redirect a catalog choice to another value.
    for answer in answers:
        if not answer.get('default'):
            continue
        topic, value = answer['question_id'], answer['value']
        if topic in ('region', 'website_region'):
            facts['region'] = next(code for code, name in REGIONS.items() if value in (name, code))
        elif topic == 'workload':
            facts[value.lower()] = True
        elif topic == 'ec2_subnet':
            facts['ec2_subnet_cidr'] = value
        elif topic == 'ec2_access':
            facts['access'] = 'isolated'
        elif topic == 'website_size':
            facts['size'] = 'small'
        elif topic == 'website_delivery':
            facts['delivery'] = 'prepare'
        elif topic == 'website_application':
            facts['application'] = value


def record_defaults(requirements, answers):
    facts = requirements['facts']
    for answer in answers:
        topic = answer['question_id']
        field = {'workload': answer['value'].lower(), 'ec2_access': 'access',
                 'ec2_subnet': 'ec2_subnet_cidr'}.get(topic, topic.removeprefix('website_'))
        if answer.get('default') and field in facts:
            requirements['assumptions'].append({'field': field, 'value': facts.pop(field),
                                                 'reason': 'Recommended option'})


def summary(requirements, vi):
    labels = {'region': 'khu vực', 'application': 'ứng dụng', 'size': 'cỡ máy', 'delivery': 'cài đặt',
              'network': 'mạng', 'access': 'truy cập', 'bucket_name': 'tên kho', 'instance_type': 'loại máy',
              'versioning': 'lưu phiên bản', 'subnet_cidrs': 'mạng con', 'vpc_cidr': 'dải mạng',
              'ec2_subnet_cidr': 'mạng con của máy', 'image': 'gói Docker', 'port': 'cổng'}
    def display(key, value):
        if key == 'size':
            return requirements['spec']['instance_type']
        if type(value) is bool:
            return ('bật' if value else 'tắt') if vi else ('on' if value else 'off')
        if isinstance(value, list):
            return ', '.join(value)
        return {'public HTTP, SSM administration': 'ai cũng truy cập được (HTTP)' if vi else value,
                'variable': 'bạn nhập sau' if vi else 'provide later',
                'prepare': 'chuẩn bị máy trước, cài sau' if vi else 'install later',
                'isolated': 'không nối Internet' if vi else 'isolated',
                '$prefix': 'tên tự động' if vi else 'automatic name'}.get(value, str(value))

    def describe(items):
        def label(key):
            name = key.upper() if key in ('ec2', 's3', 'vpc', 'ami') else key.replace('_', ' ')
            return labels.get(key, name) if vi else name
        return ', '.join(f'{label(key)} = {display(key, value)}' for key, value in items if value is not None)

    defaults = describe((a['field'], a['value']) for a in requirements['assumptions'])
    given = describe(requirements['facts'].items())
    if vi:
        return f"Bạn đã chọn — {given or 'không có'}.\n\nMặc định — {defaults or 'không có'}.\n\nBạn có thể gõ yêu cầu để thay đổi."
    return f"You chose — {given or 'none'}.\n\nDefaults — {defaults or 'none'}.\n\nType a message to change these choices."
