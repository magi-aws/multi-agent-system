"""Compose a routed network from explicit chat inputs, without model inference."""
from ipaddress import IPv4Network
import re
import unicodedata

from .blueprint_contract import MOST_SERVERS, VERSION, require
from .blueprint_render import GROUP, IGW, NAT, SUBNET, TABLE, VPC
from .blueprint_services import ASSOC, DB, LB, LISTENER, ROUTE, SUBNETS, TG, VM
from .catalog import REGIONS
from .coverage import NUMBERS, PARTS, plain
from .providers import AgentError


BALANCER = r'(?:application load balancer|alb|load balancer|(?:bo )?can bang tai)'
ZONE = r'(?:availability zones?|azs?|zones?|vung san sang)'
NUMBER = r'(?:\d{1,4}|' + '|'.join(NUMBERS) + ')'
PRIVATE = r'(?:private|rieng(?: tu)?)'
SERVER = r'(?:(?:may (?:chu )?)?ec2(?: instances?| servers?)?|servers?|may chu)'
STORE = r'(?:amazon rds|aws rds|rds|database|db|co so du lieu|csdl)'
ENGINE = r'(?:postgres(?:ql)?|postgre)'
DATABASE = r'(?:rds|postgres(?:ql)?|database|co so du lieu|csdl)'
NAT_NAME = r'nat(?: gateways?)?'
REGION = r'[a-z]{2}-(?:[a-z]+-)+\d'


def requested(request):
    text = plain(request)
    server = re.search(rf'\b{SERVER}\b', text)
    # Isolated EC2 requests often specify both no inbound traffic and no NAT.
    positive = re.sub(r'\b(?:no|without|khong(?: can| co| dung)?) (?:inbound (?:or|hoac|va|and) )?nat\b', '', text)
    if re.search(r'\bnat\b', positive) and (server or re.search(r'\b(vpc|subnets?)\b', text)):
        return True
    if re.search(r'\bpeering\b', text) or re.search(r'\b(?:lambda|fargate|sagemaker)\b', text) and re.search(
            rf'\b(?:{BALANCER}|api gateway|sqs|s3|ecr|dynamodb|cloudwatch)\b', text):
        return True
    if not server:
        return False
    if re.search(rf'\b({BALANCER}|worker|bastion)\b', text):
        return True
    # A static or CDN website is handled by its own intake.
    if 'cloudfront' in text and '/api/' in text:
        return True
    if re.search(r'\b(?:cloudfront|s3)\b', text) and re.search(r'\b(?:web(?:site)?|trang web|cdn|static|tinh|cognito)\b', text):
        return False
    return bool(re.search(rf'\b({DATABASE}|mariadb|mysql)\b', text)
                or re.fullmatch(r'vpc \+ \d+ ec2 (?:private|rieng)', text))


def number(value):
    return int(value) if value.isdigit() else NUMBERS[value]


class Unsupported(AgentError):
    def __init__(self, phrase, offer, vi, reason=''):
        message = (f'Mình chưa hỗ trợ «{phrase}». Mình có thể tạo {offer}.' if vi else
                   f'I can’t include «{phrase}» yet. I can build {offer}.')
        super().__init__('UNSUPPORTED_REQUIREMENT', reason + message)
        self.offer = offer


class Words:
    """Mask only matched spans. Never join words across an already consumed field."""
    def __init__(self, request):
        self.original = unicodedata.normalize('NFC', request)
        self.text = plain(self.original)

    def take(self, pattern, limit=1):
        matches = []

        def consume(match):
            matches.append(match)
            return '#' * len(match[0])

        self.text = re.sub(rf'\b(?:{pattern})\b', consume, self.text, count=limit)
        return matches

    def one(self, pattern):
        return next(iter(self.take(pattern)), None)

    def leftovers(self):
        self.take(r'please|build|create|make|use|place|i need|i want|set up|tao|dung|xay dung|'
                  r'giup|minh|toi|muon|can|chay|dat|nhe|cho|co|voi|va|tai|o|trong|tren|sau|'
                  r'nhung|but|and|with|for|in|on|at|across|behind|in front of|a|an|the|aws|region|khu vuc|'
                  r'ban (?:giay|quan ao|hang|banh|sach|do an|hoa|my pham|dien thoai|ve)(?: online)?|online|shop|'
                  r'ung dung|app|demo|thu nghiem|du an|project', 0)
        return [m.span() for m in re.finditer(
            r'[^#\s,;:.!?+&()]+(?:\s+[^#\s,;:.!?+&()]+)*', self.text)]

    def check(self, offer, vi):
        unread = self.text
        spans = self.leftovers()
        if not spans:
            return []
        # Coverage has already been decided by consumption. Classify the
        # remaining text only to choose between a refusal and a visible warning.
        labels = '|'.join(pattern for _, pattern in PARTS)
        attributes = (r'public|cong khai|internet|ip|private|noi bo|tang|giam|tu dong|'
                      r'du phong|standby|replica|backup|scale|scaling|install|cai|disk|o dia|'
                      r'worker|bastion|host|servers?|may|zone|az|per|moi|each|khong|without|no|'
                      r'port|cong|https?|ssh|tls|domain|ten mien|db|database|rds|sql|\w*db|\w*sql|'
                      r'ec2|nat|alb|subnets?|vpc|sagemaker|waf|nginx|apache|ubuntu|linux|windows|wordpress|nodejs|docker|cloudformation|'
                      r'cache|cluster|auto|dong bo|failover|proxy|firewall|tuong lua|software|'
                      r'add|them|enable|bat|run|chua|phan mem|giam sat|luu tru|dia chi|truc tiep|'
                      r'container|jump|iam|certificates?|volume|storage|password|memory|ram|cpu|'
                      r'oracle|ban sao|redundant|replication|scalable|autoscale|extra|increase|more|them bot')
        remaining = [self.original[a:b] for a, b in spans]
        # Quote a short clause whole. In a long one, quote the unread words with their neighbours.
        quotes = []
        for a, b in spans:
            clause = next(m for m in re.finditer(r'[^,;\n]+', self.original) if m.start() <= a < m.end())
            text = clause.group().strip()
            if len(text.split()) > 6:
                run = next(m for m in re.finditer(r'[^#,;\n]+', unread) if m.start() <= a < m.end())
                joiner = r'(?:va|voi|cho|co|o|tai|nhung|can|muon|and|but|with|for|in|needs?|a|an|the)'
                inner = re.sub(rf'^(?:\s|{joiner}\b)+', '', run.group())
                tail = re.search(rf'(?:\s|\b{joiner}\b)*$', inner)
                words = plain(self.original)
                before = re.search(r'\b(?:rds|database|o|may|ec2)\s$', words[:run.end() - len(inner)])
                after = not tail.group().strip() and re.match(r'\s*(?:database|khach|servers?|ec2)\b', words[run.end():])
                start = before.start() if before else run.end() - len(inner)
                end = run.end() + (after.end() if after else -len(tail.group()))
                text = self.original[start:end].strip()
            quotes.append(text)
        technical = [bool(re.search(rf'\d|[./]|\b(?:{labels}|{attributes})\b', plain(p))
                          or re.search(r'\b[A-Z]{2,}\b|[a-z][A-Z]', p)) for p in remaining]
        if not any(technical):
            return list(dict.fromkeys(quotes))
        raise Unsupported('», «'.join(dict.fromkeys(q for q, known in zip(quotes, technical) if known)), offer, vi)


def network(request, answers, vi, leftovers=None):
    words = Words(request)
    request = words.original
    values = {a['question_id']: plain(a['value']) for a in answers}
    if not re.search(rf'\b(?:{SERVER}|nat)\b', words.text):
        if 's3' in words.text:
            offer = 'S3 riêng tư' if vi else 'Private S3'
        elif re.search(BALANCER, words.text):
            offer = 'ALB + 1 EC2 ' + ('riêng' if vi else 'private')
        else:
            offer = 'VPC + 1 EC2 ' + ('riêng' if vi else 'private')
        raise Unsupported(request, offer, vi)
    words.one(rf'(?:without a|without|no|khong(?: can| co| dung)?) {BALANCER}')
    access = r'(?:public|internet-facing|cong khai|internal|noi bo|private)'
    lb = words.one(rf'(?:({access}) (?:application )?{BALANCER}|{BALANCER}(?: ({access})(?! (?:ec2|subnets?)))?)')
    balanced = bool(lb)
    scaling = words.one(r'auto scaling (\d{1,4}) to (\d{1,4})')
    intent = words.take(r'website|web site|trang web|web ban hang|web|customers?|visitors?|khach(?: hang)?', 0) if lb else []
    mode = (lb[1] or lb[2]) if lb else None
    public = mode not in ('internal', 'noi bo', 'private') if mode else bool(intent)
    each = rf'(?:each|every|moi|tung) {ZONE}'
    per_zone = words.one(rf'(?:{each} (?:co |dung |dat )?(?:one |mot |1 |a )?{NAT_NAME}(?: rieng)?|'
                         rf'(?:one |mot |1 |a )?{NAT_NAME}(?: rieng)?(?: (?:in|for|cho|o|tai|tren))? (?:per {ZONE}|{each}))')
    nat = per_zone or words.one(rf'(?:({NUMBER}) )?(?:shared |dung chung )?{NAT_NAME}(?: dung chung)?')
    separate = bool(per_zone)
    nat_count = number(nat[1]) if nat and not separate and nat[1] else 1
    separate = separate or nat_count > 1
    words.one(r'(?:one |mot |1 )?vpc')
    if nat_count == 0 or (nat_count > 1 and re.search('chung|shared', nat[0])):
        raise Unsupported(request, 'VPC + NAT gateway', vi)
    if nat or public:
        words.one(r'internet gateway|igw')
    zones = []
    regions = set()
    for code, city in REGIONS.items():
        if words.one(re.escape(plain(city))):
            regions.add(code)
    for match in words.take(rf'({REGION})([a-z]?)', 0):
        regions.add(match[1])
        if match[2] and match[0] not in zones:
            zones.append(match[0])
    require(len(regions) <= 1, 'blueprint.region')
    suffixes = words.one(r'(?:azs?|zones?)\s+([abc](?:(?:\s*[,/&]\s*| and | va )[abc]\b)*)')
    if suffixes:
        require(len(regions) == 1, 'blueprint.region')
        zones.extend(next(iter(regions)) + s for s in re.findall(r'\b[abc]\b', suffixes[1]))
    counts = {number(m[1]) for m in words.take(rf'({NUMBER})\s+{ZONE}', 0)}
    if zones:
        counts.add(len(zones))
    if nat_count > 1:
        if counts and counts != {nat_count}:
            raise Unsupported(request, 'VPC + NAT gateway', vi)
        counts.add(nat_count)
    # Only standalone subnet descriptions describe the network tier. A
    # placement qualifier belongs to its server and must remain visible.
    public_subnet = r'(?:public subnet|subnet public|mang cong cong)'
    public_server = re.search(
        rf'\b(?:{SERVER} (?:in |in a |trong |o |tai |vao )?{public_subnet}|'
        rf'{public_subnet} (?:for|cho) (?:{NUMBER} )?{SERVER})\b', plain(request))
    if (nat or public) and not public_server:
        words.one(r'(?:public (?:and|va) private|private (?:and|va) public) subnets?')
        words.one(r'subnets? public (?:va|and) private')
    for tier in (['public', PRIVATE] if (nat or public) and not public_server else [PRIVATE]):
        subnet = words.one(rf'(?:({NUMBER}) )?(?:{tier} subnets?|subnets? {tier})')
        if subnet and subnet[1]:
            counts.add(number(subnet[1]))
    cidr = words.one(r'(?:(?:cidr|dai ip|dai) )?((?:\d+\.){3}\d+/\d+)')
    servers = words.one(rf'(?:({NUMBER}) )?(?:{PRIVATE} )?{SERVER}(?: {PRIVATE})?')
    total = number(servers[1]) if servers and servers[1] else int(bool(servers))
    if scaling:
        low, high = int(scaling[1]), int(scaling[2])
        if (not servers or not balanced or not 1 <= low <= high <= MOST_SERVERS or
                servers[1] and total != low or counts and counts != {2}):
            raise Unsupported(request, '2 private EC2 public ALB 2 zones', vi)
        counts.add(2)
        total = low
    uploads = servers and words.one(r'private s3 uploads')
    database = servers and words.one(rf'(?:{PRIVATE} )?(?:{ENGINE}(?:(?: tren| on)? {STORE})*|(?:{STORE} )+(?:for )?{ENGINE}|{STORE}(?: {STORE})*)(?: {PRIVATE})?')
    standby = database and words.one(r'multi[ -]az')
    jobs = servers and words.one(r'sqs queue')
    props = {}
    if servers:
        if size := words.one(r't3\.(?:nano|micro|small|medium|large|xlarge|2xlarge)'):
            props['instance_type'] = size[0]
        disk = r'(?:root disk|disk|root volume|o dia|o cung|ebs|dia|o)'
        if volume := words.one(rf'(?:{disk} (\d{{1,5}})\s*gi?b|(\d{{1,5}})\s*gi?b {disk})'):
            props['root_block_device'] = dict(volume_size=int(volume[1] or volume[2]), encrypted=True)
    port, path = 80, '/'
    if balanced:
        if target := words.one(r'(?:port|cong)\s+(\d{1,5})'):
            port = int(target[1])
        if health := words.one(r'(?:health[ -]?check|kiem tra suc khoe)(?: path| tai)? (/[-\w./]+)'):
            path = request[health.start(1):health.end(1)]
    offer = 'VPC' + (' + NAT gateway' if nat else '')
    roles = re.search(rf'\b({NUMBER}) (?:web|frontend) (?:va|and|\+) ({NUMBER}) (?:workers?|backend)\b', plain(request))
    if roles:
        total = number(roles[1]) + number(roles[2])
    if servers:
        offer += f' + {total} EC2 ' + ('riêng' if vi else 'private')
        if balanced:
            offer += ' + ALB'
        if database:
            offer += ' + RDS PostgreSQL'
    if public_server:
        raise Unsupported(request, offer, vi)
    if (total > 6 or not servers) and roles:
        offer = 'VPC + 1 EC2 ' + ('riêng' if vi else 'private')
    if roles:
        reason = (f'{total} máy có 2 vai trò khác nhau. ' if vi else f'{total} servers have two different roles. ')
        raise Unsupported(request, offer, vi, reason)
    remaining = words.check(offer, vi)
    if leftovers is not None:
        leftovers.extend(remaining)
    if servers and not 1 <= total <= 6:
        raise Unsupported(request, offer.replace(f'{total} EC2', '1 EC2'), vi)
    if balanced and not mode and not intent:
        choice = values.get('network_access')
        if choice not in ('public', 'internal'):
            return dict(status='WAITING_FOR_INPUT', questions=[dict(
                id='network_access', topic='network_access', answer_schema={'type': 'string'},
                prompt='Ai được truy cập qua load balancer?' if vi else 'Who can reach the load balancer?',
                reason='Máy EC2 vẫn ở mạng riêng.' if vi else 'EC2 stays private.',
                options=[dict(value='public', label='Công khai cho khách' if vi else 'Public for visitors',
                              description='HTTP, chưa có HTTPS' if vi else 'HTTP without HTTPS', recommended=False),
                         dict(value='internal', label='Chỉ nội bộ' if vi else 'Internal only',
                              description='Trong VPC' if vi else 'Within the VPC', recommended=False)])])
        public = choice == 'public'
    multiple = balanced or database
    if not counts:
        match = re.fullmatch(r'([123])(?: (?:azs?|zones?))?', values.get('network_zones', ''))
        if not match:
            labels = (['Dùng thực tế', 'Dùng thử', 'Chỉ ở vùng AWS có đủ 3 zone'] if vi else
                      ['For real use', 'Try it out', 'Only in regions with three zones'])
            choices = [(2, labels[0]), (3, labels[2])]
            if not multiple:
                choices.insert(1, (1, labels[1]))
            reason = ('Thiết kế này cần ít nhất 2 zone.' if vi else 'This design needs at least two zones.') if multiple else (
                'Mỗi zone có một subnet public và một subnet private.' if vi else 'Each zone gets one public and one private subnet.')
            return dict(status='WAITING_FOR_INPUT', questions=[dict(
                id='network_zones', topic='network_zones', answer_schema={'type': 'string'},
                prompt='Bạn muốn chia mạng thành mấy zone?' if vi else 'How many Availability Zones?',
                reason=reason,
                options=[dict(value=str(n), label=f'{n} zone' + ('s' if not vi and n > 1 else ''),
                              description=label, recommended=n == 2) for n, label in choices])])
        counts.add(int(match[1]))
    require(len(counts) == 1 and counts <= ({2, 3} if multiple else {1, 2, 3}), 'network.zone_count')
    count = counts.pop()
    try:
        vpc = IPv4Network(cidr[1] if cidr else '10.0.0.0/16')
    except ValueError:
        require(False, 'ec2.vpc.cidr_block')
    prefix = max(24, vpc.prefixlen + (2 * count - 1).bit_length())
    require(16 <= vpc.prefixlen and prefix <= 28, 'ec2.vpc.cidr_block')
    blocks = vpc.subnets(new_prefix=prefix)
    rows = []

    def add(kind, name, *deps, **props):
        rows.append(dict(id=name, type=kind, operation='create', depends_on=list(deps), properties=props))
        return name

    dns = dict(enable_dns_hostnames=True) if scaling and jobs and not nat else {}
    add(VPC, 'main', cidr_block=str(vpc), **dns)
    tiers = {}
    if public or nat:
        add(IGW, 'internet', 'main')
    for tier, gateway in [('edge', 'internet' if public or nat else None), ('private', 'nat' if nat else None)]:
        tiers[tier] = []
        spread = tier == 'private' and separate
        for i in range(count):
            suffix = f'_{i+1}' if spread else ''
            location = dict(availability_zone=zones[i]) if zones else {}
            subnet = add(SUBNET, f'{tier}_{i+1}', 'main', cidr_block=str(next(blocks)), **location)
            tiers[tier].append(subnet)
            if gateway:
                if i == 0 or spread:
                    table = add(TABLE, tier + '_routes' + suffix, 'main')
                    add(ROUTE, tier + '_default' + suffix, table, gateway + suffix)
                add(ASSOC, 'associate_' + subnet, subnet, table)
            if tier == 'edge' and nat and (i == 0 or separate):
                index = f'_{i+1}' if separate else ''
                add(NAT, 'nat' + index, subnet, add('ec2.eip', 'address' + index))
    targets = []
    if servers:
        add(GROUP, 'outbound', 'main')
        location = re.match(rf'\s+(?:(?:in|o|tai) )?(?:(?:zone|az) )?({REGION}[a-z]|[abc])\b',
                            plain(request)[servers.end():])
        placement = next((z for z in zones if location and z.endswith(location[1])), None)
        if scaling:
            if not public or placement:
                raise Unsupported(request, offer, vi)
            props['scaling'] = dict(min_size=low, max_size=high)
        grants = []
        if scaling and (uploads or jobs):
            grants.append(add('iam.instance_profile', 'app_profile', add('iam.role', 'app_role')))
            if uploads:
                grants.append('uploads')
                if not nat:
                    add(TABLE, 'private_routes', 'main')
                    for subnet in tiers['private']:
                        add(ASSOC, 'associate_' + subnet, subnet, 'private_routes')
            if jobs:
                grants.append('jobs')
        for i in range(1 if scaling else total):
            index = zones.index(placement) if placement else i % count
            targets.append(add(VM, f'server_{i+1}', tiers['private'][index], 'outbound', *grants, **props))
    if balanced:
        require(targets, 'ec2.instance.count')
        edge = tiers['private'] if nat and not public else tiers['edge']
        add(LB, 'front', *edge, internal=not public)
        add(TG, 'pool', *targets, port=port, health_check=[dict(path=path)])
        add(LISTENER, 'http', 'front', 'pool', port=80, protocol='HTTP')
    if database:
        add(SUBNETS, 'storage', *tiers['private'])
        add(DB, 'database', 'storage', *targets, engine='postgres', **({'multi_az': True} if standby else {}))
    if uploads:
        add('s3.bucket', 'uploads', versioning=dict(versioning_configuration=[dict(status='Enabled')]))
    if jobs:
        add('sqs.queue', 'jobs', sqs_managed_sse_enabled=True)
    blueprint = dict(version=VERSION, intent='create', cloud='aws', output_format='terraform',
                     region=next(iter(regions), None), resources=rows, observed_resources=[], constraints={},
                     evidence=[], questions=[], conflicts=[], proposals=[], ready=True)
    return blueprint
