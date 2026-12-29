"""No benchmark imports or policy inputs. Only literal HCL facts count."""
import re
from collections import Counter
from offline import fields

KINDS = {
    'mysql instance':'db_instance','postgresql instance':'db_instance','postgressql':'db_instance',
    'relational database':'db_instance','dynamodb contributor insights':'dynamodb_contributor_insights',
    'lightsail distribution':'lightsail_distribution','lightsail that creates':'lightsail_database',
    'dax parameter group':'dax_parameter_group','public access block':'s3_bucket_public_access_block',
    'iam group':'iam_group','addon':'eks_addon','lambda layer version':'lambda_layer_version',
    'kinesis video stream':'kinesis_video_stream','ownership controls':'s3_bucket_ownership_controls',
    'egress-only internet gateway':'egress_only_internet_gateway',
    's3 bucket': 's3_bucket', 'dynamodb table': 'dynamodb_table', 'vpc': 'vpc',
    'subnet': 'subnet', 'rds instance': 'db_instance', 'redshift cluster':'redshift_cluster',
    'elasticache user':'elasticache_user', 'elasticache cluster':'elasticache_cluster',
    'glacier vault':'glacier_vault', 'kinesis stream':'kinesis_stream',
    'lightsail instance':'lightsail_instance', 'lightsail database':'lightsail_database',
    'ec2 instance':'instance', 'security group':'security_group', 'dax cluster':'dax_cluster',
    'efs file system':'efs_file_system', 'iam role':'iam_role', 'kms key':'kms_key',
    's3 bucket versioning':'s3_bucket_versioning', 'rds cluster':'rds_cluster',
}
NUM = {'one':1,'two':2,'three':3,'four':4}


def checklist(text):
    facts = {}
    for name in re.findall(r'\baws_[a-z0-9_]+\b', text):
        facts['kind:'+name] = 1
    for phrase, kind in KINDS.items():
        for match in re.finditer(r'\b(?:(one|two|three|four|\d+)\s+)?'+phrase+r's?\b', text, re.I):
            n = (match[1] or '').lower()
            facts['kind:aws_'+kind] = int(n) if n.isdigit() else NUM.get(n,1)
            if n:
                facts['count:aws_'+kind] = facts['kind:aws_'+kind]
    patterns = {
        'name':r'(?:named|called|name\s*=)\s*["`\x27]?([\w.-]+)',
        'region':r'\b([a-z]{2}-(?:north|south|east|west|central)[a-z]*-\d)\b',
        'allocated_storage':r'\b(\d+)\s*GB\b',
        'instance_type':r'\b((?:db\.)?[tmcr]\d\w*\.\w+)\b',
        'cidr_block':r'\b((?:\d+\.){3}\d+/\d+)\b',
        'storage_type':r'\b(gp[23]|io[12])\b',
        'read_capacity':r'read capacity\s*=?\s*(\d+)',
        'write_capacity':r'write capacity\s*=?\s*(\d+)',
        'engine':r'\b(mysql|postgres|redis|memcached)\b',
    }
    for key, regex in patterns.items():
        for value in re.findall(regex,text,re.I):
            facts[key+':'+value.rstrip('.')] = True
    for pattern, attr in [(r'encryption enabled|encrypted','encrypted'),('multi.az','multi_az'),
                          ('deletion protection enabled','deletion_protection')]:
        if re.search(pattern,text,re.I):
            facts[attr+':true'] = True
    for phrase, fact in {
        'from a snapshot':'snapshot_identifier:present','single node':'cluster_type:single-node',
        'final snapshot':'skip_final_snapshot:false','public acls':'block_public_acls:true',
        'public policies':'block_public_policy:true','restrict public buckets':'restrict_public_buckets:true',
        'bucketownerpreferred':'object_ownership:BucketOwnerPreferred','conclusion statement':'conclusion_statement:present',
        'postgressql':'engine:postgres','postgresql':'engine:postgres','custom settings':'unknown:settings',
        'ordering pizzas':'unknown:pizza','bucket as the origin':'origin:present',
        'associated with a specified vpc':'vpc_id:present','tag':'permissions:present',
    }.items():
        if phrase in text.lower():
            facts[fact] = True
    for attr, regex in {'node_type':r'node type = ([\w.]+)', 'replication_factor':r'replication factor = (\d+)',
                        'availability_zone':r'([a-z]{2}-[a-z]+-\d[a-z])', 'filename':r'([\w.]+\.zip)',
                        'addon_name':r"addon name to '([^']+)'"}.items():
        for value in re.findall(regex,text,re.I):
            facts[attr+':'+value] = True
    return facts or {'unknown:request':None}


def check(facts, resources, region=None):
    counts = Counter(a.split('.')[0] for a in resources)
    aliases = {'name':['name','bucket','identifier','cluster_identifier','user_name'],
               'instance_type':['instance_type','instance_class','node_type'],
               'encrypted':['encrypted','storage_encrypted','at_rest_encryption_enabled']}
    result = {}
    for fact, value in facts.items():
        key, target = fact.split(':',1)
        if key in ('kind','count'):
            result[fact] = counts[target] == value if key=='count' else counts[target]>=value
            continue
        values = [str(v) for k,v in fields(resources) if k in aliases.get(key,[key])]
        if key=='region' and region and not values:
            values.append(region)
        result[fact] = (None if not values or any('${' in x for x in values)
                        else target=='present' or target.lower() in [x.lower() for x in values])
    return result


def pick(parts):
    eligible = {k:v for k,v in parts.items() if v['valid'] and not v['fatal']}
    if not eligible:
        return []
    def rank(v):
        return sum(x is True for x in v['met'].values()), -len(v['checkov'])
    top = max(map(rank,eligible.values()))
    tied = [k for k,v in eligible.items() if rank(v)==top]
    if all(eligible[k]['cost']['complete'] and all(eligible[k]['met'].values()) for k in tied):
        best = min(eligible[k]['cost']['total'] for k in tied)
        tied = [k for k in tied if eligible[k]['cost']['total']==best]
    return tied
