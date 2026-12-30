"""AWS documentation pages that back the plain-language explanations in chat.

Only these fixed page addresses are requested, never a person's words. Each page lists a sentence that
supports the explanation. If AWS changes the page and the sentence is gone, no source is claimed.
"""

from concurrent.futures import ThreadPoolExecutor, TimeoutError as WaitTimeout
from threading import Lock
import re
import time

from .client import KnowledgeError

ROOT = 'https://docs.aws.amazon.com/'
PAGES = {
    's3': ('Amazon S3', 'AmazonS3/latest/userguide/Welcome.html', 'is an object storage service'),
    'versioning': ('S3 Versioning', 'AmazonS3/latest/userguide/Versioning.html', 'keeping multiple variants of an object in the same bucket'),
    'ec2': ('Amazon EC2', 'AWSEC2/latest/UserGuide/concepts.html', 'is a virtual server in the AWS'),
    'ebs': ('Amazon EBS', 'ebs/latest/userguide/what-is-ebs.html', 'storage volumes that you attach to Amazon EC2 instances'),
    'vpc': ('Amazon VPC', 'vpc/latest/userguide/what-is-amazon-vpc.html', 'logically isolated virtual network'),
    'subnet': ('Subnet', 'vpc/latest/userguide/configure-subnets.html', 'is a range of IP addresses in your VPC'),
    'security group': ('Security group', 'vpc/latest/userguide/vpc-security-groups.html', 'controls the traffic that is allowed to reach and leave'),
    'route table': ('Route table', 'vpc/latest/userguide/VPC_Route_Tables.html', 'determine where network traffic from your subnet or gateway is directed'),
    'internet gateway': ('Internet gateway', 'vpc/latest/userguide/VPC_Internet_Gateway.html', 'allows communication between your VPC and the internet'),
    'nat gateway': ('NAT gateway', 'vpc/latest/userguide/vpc-nat-gateway.html', "external services can't initiate a connection with those instances"),
    'cloudfront': ('Amazon CloudFront', 'AmazonCloudFront/latest/DeveloperGuide/Introduction.html', 'speeds up distribution of your static and dynamic web content'),
    'iam role': ('IAM role', 'IAM/latest/UserGuide/id_roles.html', 'does not have standard long-term credentials such as a password'),
    'lambda': ('AWS Lambda', 'lambda/latest/dg/welcome.html', 'run code without provisioning or managing servers'),
    'rds': ('Amazon RDS', 'AmazonRDS/latest/UserGuide/Welcome.html', 'easier to set up, operate, and scale a relational database'),
    'dynamodb': ('Amazon DynamoDB', 'amazondynamodb/latest/developerguide/Introduction.html', 'NoSQL database'),
    'api gateway': ('Amazon API Gateway', 'apigateway/latest/developerguide/welcome.html', 'creating, publishing, maintaining, monitoring, and securing'),
    'cognito': ('Amazon Cognito', 'cognito/latest/developerguide/what-is-amazon-cognito.html', 'is an identity platform for web and mobile apps'),
    'route 53': ('Amazon Route 53', 'Route53/latest/DeveloperGuide/Welcome.html', 'domain registration, DNS routing, and health checking'),
    'acm': ('AWS Certificate Manager', 'acm/latest/userguide/acm-overview.html', 'creating, storing, and renewing'),
    'load balancer': ('Elastic Load Balancing', 'elasticloadbalancing/latest/userguide/what-is-load-balancing.html', 'routes traffic only to the healthy targets'),
    'auto scaling': ('Amazon EC2 Auto Scaling', 'autoscaling/ec2/userguide/what-is-amazon-ec2-auto-scaling.html', 'correct number of Amazon EC2 instances'),
    'ecs': ('Amazon ECS', 'AmazonECS/latest/developerguide/Welcome.html', 'container orchestration service'),
    'cloudwatch': ('Amazon CloudWatch', 'AmazonCloudWatch/latest/monitoring/WhatIsCloudWatch.html', 'monitors your Amazon Web Services (AWS) resources'),
    'session manager': ('Session Manager', 'systems-manager/latest/userguide/session-manager.html', 'browser-based shell'),
    'sagemaker': ('Amazon SageMaker AI', 'sagemaker/latest/dg/whatis.html', 'build, train, and deploy ML models'),
    'bedrock': ('Amazon Bedrock', 'bedrock/latest/userguide/what-is-bedrock.html', 'access to high-performing foundation models'),
    'cloudformation': ('AWS CloudFormation', 'AWSCloudFormation/latest/UserGuide/Welcome.html', 'template that describes all the AWS resources that you want'),
    'two zones': ('AWS Well-Architected', 'wellarchitected/latest/reliability-pillar/rel_fault_isolation_multiaz_region_system.html',
                  'is to avoid single points of failure'),
    'rds standby': ('Amazon RDS Multi-AZ', 'AmazonRDS/latest/UserGuide/Concepts.MultiAZ.Failover.html', 'times are typically 60–120 seconds'),
    'region': ('AWS Region', 'AWSEC2/latest/UserGuide/using-regions-availability-zones.html', 'Regions are separate geographic areas'),
}
KEEP, RETRY, WAIT = 24 * 3600, 300, 5
_cache, _loading, _lock = {}, {}, Lock()
# One request at a time: the public server answers 429 to bursts.
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='aws-docs')


def _plain(text):
    return re.sub(r'\s+', ' ', re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', text).replace('*', '')
                  .replace('’', "'")).casefold()


def _load(endpoint, key):
    title, path, evidence = PAGES[key]
    row = None
    try:
        page = endpoint.request('read_documentation', {'requests': [{'url': ROOT + path, 'max_length': 8000}]})
        if _plain(evidence) in _plain(page['text'].replace('\\n', ' ')):
            row = {'title': title, 'url': ROOT + path}
    except KnowledgeError:
        pass
    with _lock:
        _cache[key] = (time.monotonic() + (KEEP if row else RETRY), row)
        _loading.pop(key, None)
    return row


def source(endpoint, key):
    """Return a checked source page, or None. A slow page is kept for the next question."""
    if key not in PAGES or endpoint is None:
        return None
    with _lock:
        expires, row = _cache.get(key, (0, None))
        if expires > time.monotonic():
            return row
        future = _loading.get(key)
        if future is None:
            future = _loading[key] = _worker.submit(_load, endpoint, key)
    try:
        return future.result(timeout=WAIT)
    except WaitTimeout:
        return None
