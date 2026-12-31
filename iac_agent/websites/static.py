"""Private S3 origin and public, read-only CloudFront distribution."""
import re

from lark.exceptions import LarkError
import yaml

from .. import catalog
from ..edits_common import invalid
from ..hcl import load_hcl, render_hcl
from ..providers import AgentError
from ..terraform import TERRAFORM_SETTINGS
from .intake import normalized

VERSION = 'aws-static-site-v1'
BUCKET = 'aws_s3_bucket.app'
CDN = 'aws_cloudfront_distribution.app'


def prepare(request, answers):
    facts = catalog.fixture_intake('S3 bucket ' + request, answers)['facts']
    text = normalized(request + ' ' + ' '.join(a['value'] for a in answers))
    name = re.search(r'\b(?:bucket (?:named|name|called|ten(?: la)?)|ten bucket(?: la)?)[: ]+([a-z0-9.-]+)', text)
    spec = dict(s3=True, region=facts.get('region', 'ap-southeast-1'),
                bucket_name=name[1].rstrip('.') if name else facts.get('bucket_name', catalog.BUCKET_PREFIX),
                versioning=bool(facts.get('versioning') or 'giu ban cu' in text)
                and not re.search(r'\b(?:tat|disable|no|without|khong bat) versioning|versioning off|khong giu ban cu', text),
                default_page='index.html')
    extras = re.search(r'\b(?:multi.?az|da az|multi.region|uptime|sla|waf|route ?53|acm|(?:custom|own) domain|ten mien|contact form|bieu mau|log ?in|sign ?in|dang nhap|database|api|lambda)\b',
                       re.sub(r'\b(?:no|without|khong(?: can| dung)?)\s+[\w ]{2,30}', '', text))
    if not valid(spec) or extras or re.search(r'\b(?:internal only|staff only|private website|noi bo|public bucket|bucket public)\b', text):
        raise AgentError('UNSUPPORTED_REQUIREMENT', 'Expected a public site with a private S3 origin.')
    return requirements(spec)


def valid(spec):
    return (spec['region'] in catalog.REGIONS and type(spec['versioning']) is bool
            and (spec['bucket_name'] == catalog.BUCKET_PREFIX or catalog.valid_bucket(spec['bucket_name']))
            and re.fullmatch(r'[A-Za-z0-9_-]{1,80}\.html', spec['default_page'])
            and spec['default_page'] != '404.html')


def requirements(spec, previous=None, changed=None):
    return dict(catalog_version=VERSION, profile='static', facts=spec.copy(), spec=spec, assumptions=[],
                dod=[dict(id='site.' + key, required=True) for key in GROUPS])


def fields(spec):
    def field(key, node, label, default, **limits):
        return dict(node=node, label=label, default=default, value=spec[key], **limits)

    return {
        'region': field('region', '*', 'AWS Region', 'ap-southeast-1', options=list(catalog.REGIONS)),
        'bucket_name': field('bucket_name', BUCKET, 'Bucket name', catalog.BUCKET_PREFIX, limit=63),
        'versioning': field('versioning', BUCKET, 'Keep previous versions', False),
        'default_page': field('default_page', CDN, 'Default page', 'index.html', limit=85),
    }


def patch(spec, schema, changes):
    spec.update(changes)
    if not valid(spec):
        invalid()


def effects(old, spec, schema, changes, changed, undo):
    replacement = bool(changed & {'region', 'bucket_name'})
    return dict(public=False, replacement=replacement, valid=False, changes=changes,
                affected=[BUCKET, CDN] if replacement else [schema[k]['node'] for k in changes])


def render(spec):
    if not valid(spec):
        raise ValueError('Invalid website settings')
    name = spec['bucket_name']
    bucket = {'bucket_prefix': 'magi-site-'} if name == catalog.BUCKET_PREFIX else {'bucket': name}
    resources = {'aws_s3_bucket': {'app': bucket}}
    if spec['versioning']:
        resources['aws_s3_bucket_versioning'] = {'app': {'bucket': '${aws_s3_bucket.app.id}',
            'versioning_configuration': {'status': 'Enabled'}}}
    prefix = render_hcl({'terraform': TERRAFORM_SETTINGS, 'provider': {'aws': {'region': spec['region']}},
                         'resource': resources})
    return prefix + SITE.replace('index.html', spec['default_page'])


SITE = '''
resource "aws_s3_bucket_public_access_block" "app" {
  bucket                  = aws_s3_bucket.app.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "app" {
  bucket = aws_s3_bucket.app.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "app" {
  bucket = aws_s3_bucket.app.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_object" "home" {
  bucket       = aws_s3_bucket.app.id
  key          = "index.html"
  content_type = "text/html"
  content      = "<!doctype html><title>Welcome</title><h1>Hello, world!</h1>"
  lifecycle {
    ignore_changes = [content]
  }
}

resource "aws_s3_object" "missing" {
  bucket       = aws_s3_bucket.app.id
  key          = "404.html"
  content_type = "text/html"
  content      = "<!doctype html><title>404</title><h1>Page not found</h1><a href='/'>Home</a>"
}

resource "aws_cloudfront_origin_access_control" "app" {
  name                              = aws_s3_bucket.app.id
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

data "aws_cloudfront_cache_policy" "app" {
  name = "Managed-CachingOptimized"
}

data "aws_cloudfront_response_headers_policy" "app" {
  name = "Managed-SecurityHeadersPolicy"
}

resource "aws_cloudfront_distribution" "app" {
  enabled             = true
  default_root_object = "index.html"
  origin {
    domain_name              = aws_s3_bucket.app.bucket_regional_domain_name
    origin_id                = "site"
    origin_access_control_id = aws_cloudfront_origin_access_control.app.id
  }
  default_cache_behavior {
    target_origin_id           = "site"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    viewer_protocol_policy     = "redirect-to-https"
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.app.id
    response_headers_policy_id = data.aws_cloudfront_response_headers_policy.app.id
  }
  custom_error_response {
    error_code         = 403
    response_code      = 404
    response_page_path = "/404.html"
  }
  custom_error_response {
    error_code         = 404
    response_code      = 404
    response_page_path = "/404.html"
  }
  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }
  viewer_certificate {
    cloudfront_default_certificate = true
  }
}

resource "aws_s3_bucket_policy" "app" {
  bucket = aws_s3_bucket.app.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "cloudfront.amazonaws.com" }
      Action    = "s3:GetObject"
      Resource  = "${aws_s3_bucket.app.arn}/*"
      Condition = { StringEquals = { "aws:SourceArn" = aws_cloudfront_distribution.app.arn } }
    }]
  })
}

output "url" {
  value = "https://${aws_cloudfront_distribution.app.domain_name}"
}

output "bucket_name" {
  value = aws_s3_bucket.app.id
}

output "distribution_id" {
  value = aws_cloudfront_distribution.app.id
}
'''

GROUPS = {
    'bucket': ['aws_s3_bucket', 'aws_s3_bucket_versioning'],
    'private': ['aws_s3_bucket_public_access_block', 'aws_s3_bucket_ownership_controls'],
    'encryption': ['aws_s3_bucket_server_side_encryption_configuration'],
    'pages': ['aws_s3_object'],
    'signed_origin': ['aws_cloudfront_origin_access_control'],
    'distribution': ['aws_cloudfront_distribution'],
    'source_arn': ['aws_s3_bucket_policy'],
    'contract': [],
}


def stack(spec):
    """The same closed design for CloudFormation. It cannot upload files, so the first page is a separate step."""
    sub = lambda text: {'Fn::Sub': text}
    att = lambda name, field: {'Fn::GetAtt': [name, field]}
    bucket = dict(
        PublicAccessBlockConfiguration=dict.fromkeys(
            ('BlockPublicAcls', 'BlockPublicPolicy', 'IgnorePublicAcls', 'RestrictPublicBuckets'), True),
        OwnershipControls={'Rules': [{'ObjectOwnership': 'BucketOwnerEnforced'}]},
        BucketEncryption={'ServerSideEncryptionConfiguration': [{'ServerSideEncryptionByDefault': {'SSEAlgorithm': 'AES256'}}]})
    if spec['bucket_name'] != catalog.BUCKET_PREFIX:
        bucket['BucketName'] = spec['bucket_name']
    if spec['versioning']:
        bucket['VersioningConfiguration'] = {'Status': 'Enabled'}
    distribution = dict(
        Enabled=True, DefaultRootObject=spec['default_page'],
        Origins=[dict(Id='site', DomainName=att('Bucket', 'RegionalDomainName'), S3OriginConfig={'OriginAccessIdentity': ''},
                      OriginAccessControlId={'Ref': 'OriginAccess'})],
        # Managed-CachingOptimized and Managed-SecurityHeadersPolicy, the IDs AWS publishes for every account.
        DefaultCacheBehavior=dict(TargetOriginId='site', AllowedMethods=['GET', 'HEAD'], CachedMethods=['GET', 'HEAD'],
                                  ViewerProtocolPolicy='redirect-to-https', Compress=True,
                                  CachePolicyId='658327ea-f89d-4fab-a63d-7e88639e58f6',
                                  ResponseHeadersPolicyId='67f7725c-6f97-4210-82d7-5512b31e9d03'),
        CustomErrorResponses=[dict(ErrorCode=code, ResponseCode=404, ResponsePagePath='/404.html') for code in (403, 404)])
    policy = {'Version': '2012-10-17', 'Statement': [dict(
        Effect='Allow', Principal={'Service': 'cloudfront.amazonaws.com'}, Action='s3:GetObject', Resource=sub('${Bucket.Arn}/*'),
        Condition={'StringEquals': {'aws:SourceArn': sub('arn:${AWS::Partition}:cloudfront::${AWS::AccountId}:distribution/${Distribution}')}})]}
    resource = lambda kind, **properties: {'Type': 'AWS::' + kind, 'Properties': properties}
    return yaml.safe_dump({
        'AWSTemplateFormatVersion': '2010-09-09', 'Description': f"AWS Region {spec['region']}",
        'Resources': {
            'Bucket': resource('S3::Bucket', **bucket),
            'OriginAccess': resource('CloudFront::OriginAccessControl', OriginAccessControlConfig=dict(
                Name=sub('${AWS::StackName}-site'), OriginAccessControlOriginType='s3', SigningBehavior='always', SigningProtocol='sigv4')),
            'Distribution': resource('CloudFront::Distribution', DistributionConfig=distribution),
            'BucketPolicy': resource('S3::BucketPolicy', Bucket={'Ref': 'Bucket'}, PolicyDocument=policy)},
        'Outputs': {'Url': {'Value': sub('https://${Distribution.DomainName}')}, 'BucketName': {'Value': {'Ref': 'Bucket'}},
                    'DistributionId': {'Value': {'Ref': 'Distribution'}}}}, sort_keys=False, width=120)


def verify(source, spec):
    # Closed template. Compare complete parsed blocks, including any extra grants or origins.
    try:
        actual = load_hcl(source)
        expected = load_hcl(render(spec))
    except (LarkError, ValueError, KeyError, TypeError):
        return None, [dict(id='terraform.hcl', required=True, status='FAIL')]
    checks = []
    for group, kinds in GROUPS.items():
        passed = all(actual['resource'].get(k) == expected['resource'].get(k) for k in kinds) if kinds else (
            actual['resource'].keys() == expected['resource'].keys() and
            {k: v for k, v in actual.items() if k != 'resource'} ==
            {k: v for k, v in expected.items() if k != 'resource'})
        checks.append(dict(id='site.' + group, required=True, status='PASS' if passed else 'FAIL',
                           evidence=dict(resources=kinds)))
    return actual, checks


UPLOAD = 'aws s3 sync ./site "s3://$(terraform output -raw bucket_name)/"\naws cloudfront create-invalidation --distribution-id "$(terraform output -raw distribution_id)" --paths "/*"'


def guide(spec):
    return f"""# Amazon CloudFront + Amazon S3

After deployment, put {spec['default_page']} and public files in ./site. Upload and refresh cached pages.
Sau khi deploy, đặt {spec['default_page']} và các file cho khách xem vào ./site. Tải lên và làm mới cache.

```sh
{UPLOAD}
```
"""
