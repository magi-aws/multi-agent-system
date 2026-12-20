# CloudFormation source inventory and representation gaps

The original source bank has 14 CloudFormation templates from one repository.
The additional discovery run collected **18 whole templates from six AWS sample
projects**, with pinned commits, root README/license/notice files and tree/commit
evidence. All 18 parsed with the safe CloudFormation loader; only **one** contains
resource types entirely covered by the current 16-type blueprint registry.
Neither parsing nor collection is label approval or native validation.

| Project | Pinned commit | Templates |
| --- | --- | ---: |
| [ECS reference architecture](https://github.com/aws-samples/ecs-refarch-cloudformation) | `a257e226b33bd9d2a721e5afd9d7e8b66dbacfdc` | 4 |
| [CodeBuild samples](https://github.com/aws-samples/aws-codebuild-samples) | `00284b828a360aa89ac635a44d84c5a748af03d3` | 4 |
| [Secure static site](https://github.com/aws-samples/amazon-cloudfront-secure-static-site) | `660725e3b737261fd38cae6f6a6357c8be52c140` | 4 |
| [Private application](https://github.com/aws-samples/private-application-with-custom-domain-name) | `ccf85a30d8814326d147772cc0dbeb93c32c8c23` | 1 |
| [gRPC and Kinesis](https://github.com/aws-samples/aws-blog-grpc-kinesis) | `cce0edc78a11d09f0d9bb45f5da5c225d937088a` | 4 |
| [CDK project template](https://github.com/aws-samples/aws-cdk-project-template-for-devops) | `99c61e3e8995bdef05ab892c5604897efaeb24da` | 1 |

Collector: `experiments/blueprint-dataset/discover_cfn_projects.py`. The successful
run is `cfn-project-discovery-v4`, outside Git under the construction artifact
root. Its manifest covers 46 files; all hashes and template paths were checked.
It recognizes templates without AWSTemplateFormatVersion and extensionless files
under CloudFormation directories. It executes no downloaded source or AWS action.

## Before annotation or formal model evaluation

The current registry lacks routes, route tables and associations, NAT gateways,
EIPs and VPC gateway attachments. Other templates require IAM policies, bucket
policies, load balancers, CloudFront, nested stacks, custom resources or SAM
transforms. The inventory retains the complete templates and reports unsupported
types. It never removes those resources to make a source eligible.

Extend the contract and corresponding semantic checks with explicit versions,
or withhold unsupported whole-project cases. A representation limit is not a
missing user requirement: do not teach the intake model to ask an artificial
clarification merely because the current pipeline cannot express a resource.
Review nested templates, imports, external assets and policies before describing
a template as a complete runnable project.

These sources are code-only. Any request authored from their code is synthetic
and must retain that origin. The collector records license evidence but leaves
grant eligibility pending review. All derivatives from a source/project stay
together; repository and template relationships still need a grouped split
audit. This inventory has no labels, native PASS claims, approved samples,
frozen test families or training permission.
