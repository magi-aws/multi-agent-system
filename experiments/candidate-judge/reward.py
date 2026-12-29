"""No model, persistence or network. Pass a region-indexed price table in request_spec."""
import re

from cost import estimate
from evaluate import gates
from offline import fields, preflight

PORTS = (22,23,135,139,445,1433,1521,2375,2376,3306,3389,5432,5439,5900,5985,5986,
         6379,6443,9042,9200,11211,27017)
DB = {'aws_db_instance','aws_rds_cluster','aws_rds_cluster_instance','aws_redshift_cluster'}
ENCRYPT = {'aws_ebs_volume':'encrypted','aws_efs_file_system':'encrypted',
           'aws_db_instance':'storage_encrypted','aws_rds_cluster':'storage_encrypted',
           'aws_redshift_cluster':'encrypted','aws_elasticache_replication_group':'at_rest_encryption_enabled'}
BLOCK = ('block_public_acls','block_public_policy','ignore_public_acls','restrict_public_buckets')


def ref(body, addr):
    return bool(re.search(r'\$\{[^}]*\b'+re.escape(addr)+r'\.',str(body)))


def rules(resources):
    for addr,b in resources.items():
        kind = addr.split('.')[0]
        if kind in ('aws_security_group','aws_default_security_group'):
            for rule in b.get('ingress',[]):
                yield addr,rule
        if kind in ('aws_vpc_security_group_ingress_rule','aws_security_group_rule') and b.get('type')!='egress':
            yield addr,b
        if kind=='aws_lightsail_instance_public_ports':
            for rule in b.get('port_info',[]):
                yield addr,rule


def world(rule):
    value = [v for k,v in rule.items() if 'cidr' in k or k=='cidrs']
    return any(t in str(value) for t in ['0.0.0.0/0','::/0','${']) or 'cidrs' not in rule and 'cidr_list_aliases' in rule


def security(resources, source):
    fatal = []
    for addr,r in rules(resources):
        lo,hi = r.get('from_port'),r.get('to_port')
        if world(r) and (str(r.get('ip_protocol',r.get('protocol'))) in ('-1','all')
                         or type(lo)!=int or type(hi)!=int or any(lo<=p<=hi for p in PORTS)):
            fatal.append('open management/database '+addr)
    for addr,b in resources.items():
        k = addr.split('.')[0]
        text = str(b).replace('\\','')
        if k in DB and b.get('publicly_accessible',False) is not False:
            fatal.append('public database '+addr)
        if k in ENCRYPT and b.get(ENCRYPT[k]) is not True:
            fatal.append('unencrypted '+addr)
        if k == 'aws_instance' and (not b.get('root_block_device') or any(
                disk.get('encrypted') is not True for disk in b.get('root_block_device',[])+b.get('ebs_block_device',[]))):
            fatal.append('unencrypted '+addr)
        if k=='aws_launch_template' and not any(key=='encrypted' and str(v).lower()=='true' for key,v in fields(b)):
            fatal.append('unencrypted '+addr)
        if k=='aws_sqs_queue' and (b.get('sqs_managed_sse_enabled') is False and not b.get('kms_master_key_id')):
            fatal.append('unencrypted '+addr)
        if k=='aws_s3_bucket':
            encrypted = any(a.startswith('aws_s3_bucket_server_side_encryption_configuration.')
                and ref(c.get('bucket'),addr) and any(key=='sse_algorithm' and val in ('AES256','aws:kms','aws:kms:dsse')
                for key,val in fields(c)) for a,c in resources.items())
            if not encrypted:
                fatal.append('unencrypted '+addr)
        if k.startswith('aws_s3_bucket') and (b.get('acl') in ('public-read','public-read-write','authenticated-read')
                or re.search(r'(?i)principal["\x27]?\s*[:=]\s*(?:\{\s*"?AWS"?\s*[:=]\s*)?\[?\s*"\*"',text)
                and re.search(r'(?i)effect"?\s*[:=]\s*"allow"',text)):
            fatal.append('public bucket '+addr)
        if k.startswith('aws_iam_') and ('AdministratorAccess' in text or
            re.search(r'(?i)action"?\s*[:=]\s*(?:\[[^\]]*)?"(?:\*|\*:\*)"',text)
            and re.search(r'(?i)effect"?\s*[:=]\s*"allow"',text)):
            fatal.append('wildcard admin '+addr)
        for key,val in fields(b):
            if re.fullmatch(r'(?i)(?:master_|db_)?password|secret(?:_key|_string)?|access_key|api_key|private_key|token',key):
                if val and not str(val).startswith('${'):
                    fatal.append('secret '+addr)
    if re.search(r'AKIA[A-Z0-9]{16}|BEGIN [A-Z ]*PRIVATE KEY|(?i:password|secret_key|api_key)\s*=\s*[\x27"]?[a-zA-Z0-9!_-]{6,}|variable\s+"[^"]*(?:password|secret|token|api_key)[^"]*"\s*\{[^}]*default\s*=\s*"[^"]+',source):
        fatal.append('secret literal')
    return sorted(set(fatal))


def checks(spec, resources, fatal):
    def group(*types):
        return {a:b for a,b in resources.items() if a.split('.')[0] in types}
    def binds(kind, target, field, **attrs):
        return any(ref(b.get(field),target) and all(b.get(k)==v for k,v in attrs.items())
                   for b in group(kind).values())

    buckets = group('aws_s3_bucket')
    dbs = group('aws_db_instance','aws_rds_cluster')
    compute = group('aws_instance','aws_lambda_function','aws_ecs_task_definition','aws_launch_template')
    data = {**buckets,**dbs,**group('aws_ebs_volume','aws_efs_file_system','aws_instance','aws_dynamodb_table')}
    private = bool(buckets) and all(binds('aws_s3_bucket_public_access_block',a,'bucket',
                                          **dict.fromkeys(BLOCK,True)) for a in buckets)
    version = bool(buckets) and all(binds('aws_s3_bucket_versioning',a,'bucket') and any(
        ref(b.get('bucket'),a) and any(x.get('status')=='Enabled' for x in b.get('versioning_configuration',[]))
        for b in group('aws_s3_bucket_versioning').values()) for a in buckets)
    def connected(a,b):
        if not compute:
            return True
        return any(ref(c,a) or any(ref(c,g) and ref(b,h) and any(ref(r,g) and ref(r,h)
            for r in resources.values()) for g in group('aws_security_group') for h in group('aws_security_group'))
            for c in compute.values())
    db = bool(dbs) and all(b.get('publicly_accessible',False) is False and connected(a,b) for a,b in dbs.items())
    backup = db and all(isinstance(b.get('backup_retention_period'),int) and b['backup_retention_period']>0
                        for b in dbs.values())
    multi = db and all(b.get('multi_az') is True or len(set(b.get('availability_zones',[])))>=2 or len({i.get('availability_zone') for i in
        group('aws_rds_cluster_instance').values() if ref(i,a) and i.get('availability_zone')})>=2 for a,b in dbs.items())
    cdn = any(b.get('enabled') is True and any(ref(b.get('origin'),a) for a in buckets) and
              any(x.get('viewer_protocol_policy') in ('redirect-to-https','https-only')
                  for x in b.get('default_cache_behavior',[])) for b in group('aws_cloudfront_distribution').values())
    amplify = any(binds('aws_amplify_branch',a,'app_id') and not b.get('enable_basic_auth')
                  for a,b in group('aws_amplify_app').items())
    url = any(any(ref(b.get('function_name'),a) for a in group('aws_lambda_function'))
              for b in group('aws_lambda_function_url').values())
    integration = group('aws_apigatewayv2_integration','aws_api_gateway_integration')
    gateway = any(not b.get('disable_execute_api_endpoint') and
        any(ref(i,a) and any(ref(i,x) for x in [*compute,*buckets,*group('aws_sqs_queue')])
            for i in integration.values()) and any(ref(s,a) for s in group('aws_apigatewayv2_stage','aws_api_gateway_stage').values())
        for a,b in group('aws_apigatewayv2_api','aws_api_gateway_rest_api').items())
    api = url or gateway or any(binds('aws_appsync_resolver',a,'api_id') for a in group('aws_appsync_graphql_api'))
    web = any(b.get('associate_public_ip_address') is True and any(world(r) and r.get('from_port') in (80,443)
              and (ref(b.get('vpc_security_group_ids'),sg) or ref(b.get('vpc_security_group_ids'),g) and ref(r,g))
              for sg,r in rules(resources) for g in group('aws_security_group')) for b in group('aws_instance').values())
    queue = gateway and any(ref(i,a) for i in integration.values() for a in group('aws_sqs_queue'))
    scheduled = any(b.get('schedule_expression') and any(ref(b,c) for c in compute)
                    for b in group('aws_scheduler_schedule').values()) or any(b.get('schedule_expression') and
                    any(ref(t,a) and any(ref(t,c) for c in compute) for t in group('aws_cloudwatch_event_target').values())
                    for a,b in group('aws_cloudwatch_event_rule').items())
    result = {'storage private':private and not any('public bucket' in f for f in fatal), 'versioning':version,
              'database private': db, 'automatic backup':backup, 'at least two availability zones':multi,
              'deletion protection':db and all(b.get('deletion_protection') is True for b in dbs.values()),
              'encryption at rest': bool(data) and not any('unencrypted' in x for x in fatal),
              'api public':api,'website public':cdn or amplify or web,'https':cdn or amplify or api or (None if web else False),
              'low idle cost':api and not group('aws_instance','aws_db_instance','aws_nat_gateway'),
              'handles spikes':True if cdn or amplify else None, 'queue or retry storage':queue,
              'scheduled':scheduled,'no permanently running server':scheduled and not group('aws_instance'),
              'admin access restricted':None if group('aws_instance') else False}
    return {m:result.get(m) for m in spec['must']}


def score(spec, source, gate):
    if not gate['valid']:
        return dict(total=0, parts=gate, reasons=[gate['error']])
    resources = preflight(source)
    fatal = security(resources,source)
    met = checks(spec,resources,fatal)
    n = len(met)
    hits = sum(v is True for v in met.values())
    cost = estimate(spec,resources)
    # Within each requirement band, one fewer finding always beats any price difference.
    count = len(gate['checkov'])
    price = 0
    if hits==n and n and cost['complete']:
        price = 1/(1+cost['total'])
    security_part = 1/(count+2) + price/((count+1)*(count+2))
    total = 0.05 if fatal else .1+.9*(hits+security_part)/(n+1)
    reasons = fatal+[m+(' unknown' if v is None else ' unmet') for m,v in met.items() if not v]
    if not cost['complete']:
        reasons.append('incomplete '+', '.join(cost['unpriced']))
    if cost['complete'] and cost['total']>spec.get('max_usd_month',float('inf')):
        reasons.append('over budget')
    return dict(total=total, parts=dict(**gate,fatal=fatal, met=met,hits=hits,cost=cost),reasons=reasons)


def reward(request_spec, terraform):
    return score(request_spec,terraform,gates(terraform,[]))
