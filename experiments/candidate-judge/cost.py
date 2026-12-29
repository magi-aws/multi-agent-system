"""Offline rates, using MAGI's quantity planner. Missing mappings never imply free service."""
from decimal import Decimal
from iac_agent.costs.planning import DEFAULT_USAGE, plan_cost
from iac_agent.costs.public import price_number

FREE = set("""aws_vpc aws_subnet aws_security_group aws_security_group_rule
aws_vpc_security_group_ingress_rule aws_vpc_security_group_egress_rule aws_internet_gateway
aws_route aws_route_table aws_route_table_association aws_db_subnet_group aws_db_parameter_group
aws_iam_group aws_iam_group_policy aws_s3_bucket_ownership_controls aws_s3_bucket_lifecycle_configuration
aws_iam_role aws_iam_role_policy aws_iam_policy aws_iam_role_policy_attachment aws_iam_instance_profile
aws_s3_bucket_public_access_block aws_s3_bucket_versioning aws_s3_bucket_policy
aws_s3_bucket_server_side_encryption_configuration aws_cloudfront_origin_access_control
aws_cloudfront_origin_access_identity aws_amplify_branch aws_lambda_permission""".split())


def estimate(spec, resources):
    region = spec['region']
    prices = spec['prices'].get(region,{})
    doc = {}
    usage = {**DEFAULT_USAGE, **spec.get('usage',{})}
    for addr, body in resources.items():
        kind, name = addr.split('.',1)
        config = dict(body)
        if config.get('root_block_device'):
            config['root_block_device'] = config['root_block_device'][0]
        doc.setdefault(kind,{})[name] = config
    plan = plan_cost({'provider':{'aws':{'region':region}},'resource':doc}, usage, '')
    items, missing = [], set()

    def add(addr, unit, amount):
        if unit not in prices or type(amount) not in (float,int) or amount<=0:
            missing.add(addr)
        else:
            items.append((addr,unit,amount,price_number(prices[unit])*price_number(amount)))

    for line in plan['lines']:
        filters = line['filters']
        key = filters.get('instanceType') or filters.get('volumeApiName') or filters.get('group') or 'S3'
        add(line['address'],key,line['amount'])
    for addr, body in resources.items():
        kind = addr.split('.')[0]
        if body.get('region',region)!=region:
            missing.add(addr)
        if kind in FREE:
            continue
        if kind == 'aws_instance':
            if sum(a==addr for a,*_ in items)!=2 or body.get('ebs_block_device'):
                missing.add(addr)
            if body.get('associate_public_ip_address') is True:
                add(addr,'IPv4',usage['monthly_hours'])
        elif kind == 'aws_eip':
            add(addr,'IPv4',usage['monthly_hours'])
        elif kind == 'aws_db_instance':
            if body.get('engine') not in ('mysql','postgres') or body.get('storage_type')!='gp3':
                missing.add(addr)
                continue
            n = 2 if body.get('multi_az') else 1
            add(addr,body.get('instance_class'),usage['monthly_hours']*n)
            add(addr,'RDS-gp3',body.get('allocated_storage',0)*n)
        elif kind == 'aws_cloudfront_distribution':
            add(addr,'CDN-GB',spec.get('gb_served',6))
            add(addr,'CDN-HTTPS',usage['s3_get_requests'])
        elif kind == 'aws_amplify_app' and body.get('platform','WEB')=='WEB':
            add(addr,'Amplify-GB',spec.get('gb_served',6))
            add(addr,'Amplify-storage',usage['s3_storage_gb'])
        elif kind != 'aws_s3_bucket':
            missing.add(addr)
    subtotal = sum((line[-1] for line in items),Decimal(0))
    complete = not missing and bool(items)
    return dict(total=float(subtotal) if complete else None, complete=complete,
                subtotal=float(subtotal) if items else None, unpriced=sorted(missing),
                lines=[[a,k,n,str(v)] for a,k,n,v in items], usage=usage,
                assumptions=plan['assumptions'], exclusions=plan['exclusions'][:2])
