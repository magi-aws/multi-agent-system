"""Project the verified catalog document into a regional CloudFormation stack."""

import json
import os
import subprocess
import tempfile

import yaml

from . import activity
from .catalog import REGIONS
from .terraform import json_text


def ref(name):
    return {"Ref": name}


def rules(items):
    return [dict(IpProtocol=item["protocol"], FromPort=item["from_port"], ToPort=item["to_port"],
                 Description=item["description"], CidrIp=cidr)
            for item in items for cidr in item["cidr_blocks"]]


def render(document):
    resources = document["resource"]
    region = document["provider"]["aws"]["region"]
    stack = {"AWSTemplateFormatVersion": "2010-09-09", "Description": f"AWS Region {region}"}
    parameters = {}
    output = {}

    def add(name, kind, **properties):
        output[name] = {"Type": "AWS::" + kind, "Properties": properties}
        return output[name]

    if "aws_s3_bucket" in resources:
        bucket = resources["aws_s3_bucket"]["app"]
        access = resources["aws_s3_bucket_public_access_block"]["app"]
        encryption = resources["aws_s3_bucket_server_side_encryption_configuration"]["app"]["rule"]
        settings = add("Bucket", "S3::Bucket", PublicAccessBlockConfiguration=dict(
            BlockPublicAcls=access["block_public_acls"], BlockPublicPolicy=access["block_public_policy"],
            IgnorePublicAcls=access["ignore_public_acls"], RestrictPublicBuckets=access["restrict_public_buckets"]),
            BucketEncryption={"ServerSideEncryptionConfiguration": [{"ServerSideEncryptionByDefault": {
                "SSEAlgorithm": encryption["apply_server_side_encryption_by_default"]["sse_algorithm"]}}]})["Properties"]
        if "bucket" in bucket:
            if bucket["bucket"] == "${var.bucket_name}":
                parameters["BucketName"] = {"Type": "String", "Description": "Globally unique S3 bucket name"}
                settings["BucketName"] = ref("BucketName")
            else:
                settings["BucketName"] = bucket["bucket"]
        if "aws_s3_bucket_versioning" in resources:
            version = resources["aws_s3_bucket_versioning"]["app"]["versioning_configuration"]
            settings["VersioningConfiguration"] = {"Status": version["status"]}

    subnets = {}
    if "aws_vpc" in resources:
        vpc = resources["aws_vpc"]["app"]
        add("Vpc", "EC2::VPC", CidrBlock=vpc["cidr_block"], EnableDnsSupport=vpc["enable_dns_support"],
            EnableDnsHostnames=vpc.get("enable_dns_hostnames", False))
        add("Routes", "EC2::RouteTable", VpcId=ref("Vpc"))
        for index, (name, subnet) in enumerate(resources.get("aws_subnet", {}).items(), 1):
            logical = f"Subnet{index}"
            subnets["${aws_subnet." + name + ".id}"] = logical
            add(logical, "EC2::Subnet", VpcId=ref("Vpc"), CidrBlock=subnet["cidr_block"],
                MapPublicIpOnLaunch=subnet["map_public_ip_on_launch"],
                AssignIpv6AddressOnCreation=subnet["assign_ipv6_address_on_creation"])
            add(f"Association{index}", "EC2::SubnetRouteTableAssociation",
                SubnetId=ref(logical), RouteTableId=ref("Routes"))

    website = "aws_internet_gateway" in resources
    if website:
        add("Gateway", "EC2::InternetGateway")
        add("Attachment", "EC2::VPCGatewayAttachment", InternetGatewayId=ref("Gateway"), VpcId=ref("Vpc"))
        add("Internet", "EC2::Route", GatewayId=ref("Gateway"), RouteTableId=ref("Routes"),
            DestinationCidrBlock=resources["aws_route"]["internet"]["destination_cidr_block"])["DependsOn"] = "Attachment"
        add("Role", "IAM::Role", AssumeRolePolicyDocument=json.loads(resources["aws_iam_role"]["server"]["assume_role_policy"]),
            ManagedPolicyArns=[resources["aws_iam_role_policy_attachment"]["ssm"]["policy_arn"]])
        add("Profile", "IAM::InstanceProfile", Roles=[ref("Role")])

    if "aws_instance" in resources:
        group = resources["aws_security_group"]["app"]
        # Omitting egress or passing [] creates an allow-all rule in CloudFormation.
        add("SecurityGroup", "EC2::SecurityGroup", VpcId=ref("Vpc"), GroupDescription=group["description"],
            SecurityGroupIngress=rules(group["ingress"]), SecurityGroupEgress=rules(group["egress"]) or [
                dict(IpProtocol="-1", CidrIp="127.0.0.1/32", Description="Suppress default outbound access")])
        instance = resources["aws_instance"]["app"]
        image = instance["ami"]
        if website:
            parameters["Image"] = {"Type": "AWS::SSM::Parameter::Value<AWS::EC2::Image::Id>",
                                   "Default": document["data"]["aws_ssm_parameter"]["al2023"]["name"]}
            image = ref("Image")
        elif image == "${var.ami_id}":
            parameters["Image"] = {"Type": "AWS::EC2::Image::Id"}
            image = ref("Image")
        disk = instance["root_block_device"]
        ebs = {"Encrypted": disk["encrypted"]}
        device = "/dev/xvda"
        if website:
            ebs.update(VolumeSize=disk["volume_size"], VolumeType=disk["volume_type"])
        else:
            parameters["RootDevice"] = {"Type": "String", "Description": "Exact AMI root device, e.g. /dev/xvda"}
            device = ref("RootDevice")
        options = instance["metadata_options"]
        metadata = {"HttpTokens": options["http_tokens"]}
        if "http_put_response_hop_limit" in options:
            metadata["HttpPutResponseHopLimit"] = options["http_put_response_hop_limit"]
        server = add("Server", "EC2::Instance", ImageId=image, InstanceType=instance["instance_type"],
                     MetadataOptions=metadata, BlockDeviceMappings=[dict(DeviceName=device, Ebs=ebs)],
                     NetworkInterfaces=[dict(DeviceIndex="0", SubnetId=ref(subnets[instance["subnet_id"]]),
                                             AssociatePublicIpAddress=instance["associate_public_ip_address"],
                                             GroupSet=[{"Fn::GetAtt": ["SecurityGroup", "GroupId"]}])])
        if website:
            server["DependsOn"] = ["Internet", "Association1"]
            server["Properties"].update(IamInstanceProfile=ref("Profile"), UserData={"Fn::Base64": instance["user_data"]})
            stack["Outputs"] = {"PublicIp": {"Value": {"Fn::GetAtt": ["Server", "PublicIp"]}},
                                "InstanceId": {"Value": ref("Server")}}
    if parameters:
        stack["Parameters"] = parameters
    stack["Resources"] = output
    return yaml.safe_dump(stack, sort_keys=False, width=120)


def artifacts(document, template=None):
    template = template or render(document)
    region = document["provider"]["aws"]["region"]
    with activity.step("Reviewer", "tool", "cfn-lint") as seen:
        try:
            with tempfile.NamedTemporaryFile(suffix=".yaml") as file:
                file.write(template.encode())
                file.flush()
                result = subprocess.run(["cfn-lint", "--non-zero-exit-code", "error", "-r", region, "-t", file.name], capture_output=True,
                                        timeout=30, env={**os.environ, "AWS_EC2_METADATA_DISABLED": "true"})
            status = "passed" if result.returncode == 0 else "failed"
        except (OSError, subprocess.TimeoutExpired):
            status = "not validated"
        seen["status"] = {"passed": "done", "failed": "failed"}.get(status, "skipped")
    return {"template.yaml": template, "cfn-lint.json": json_text({"status": status})}


def guide(template):
    """How to run the stack, for someone doing it the first time."""
    stack = yaml.safe_load(template)
    region = stack["Description"].rsplit(" ", 1)[-1]
    place = f"{REGIONS[region]} ({region})" if region in REGIONS else region
    iam = any(r["Type"].startswith("AWS::IAM::") for r in stack["Resources"].values())
    named = any("RoleName" in r.get("Properties", {}) for r in stack["Resources"].values())
    asked = [name for name, value in stack.get("Parameters", {}).items() if "Default" not in value]
    values = "".join(f" ParameterKey={name},ParameterValue=..." for name in asked)
    command = (f"aws cloudformation create-stack --region {region} --stack-name magi-app --template-body file://template.yaml"
               + (f" --parameters{values}" if asked else "") + (" --capabilities " + ("CAPABILITY_NAMED_IAM" if named else "CAPABILITY_IAM") if iam else ""))

    site = "DistributionId" in stack.get("Outputs", {})
    upload = ("aws s3 sync ./site s3://BucketName/\naws cloudfront create-invalidation --distribution-id DistributionId --paths '/*'\n"
              if site else "")

    def steps(vi):
        lines = [
            f"Mở CloudFormation trên AWS Console và chọn {place}." if vi else
            f"Open CloudFormation in the AWS Console and switch to {place}.",
            "Chọn Create stack > Upload a template file, tải lên template.yaml." if vi else
            "Choose Create stack > Upload a template file and upload template.yaml.",
        ]
        if asked:
            lines.append(("Điền: " if vi else "Fill in: ") + ", ".join(asked) + ".")
        if iam:
            lines.append("Ở bước cuối, tick ô cho phép tạo IAM. Thiết kế này có IAM role để server chạy được." if vi else
                         "On the last step, tick the box that allows IAM resources. This design needs IAM roles to run.")
        lines.append("Xem lại chi phí ước tính trước khi tạo. AWS bắt đầu tính tiền khi stack chạy." if vi else
                     "Review the estimated cost first. AWS charges start once the stack is running.")
        lines.append("Không dùng nữa thì xóa stack để ngừng tính tiền. Kho S3 còn tệp sẽ chặn việc xóa." if vi else
                     "Delete the stack when you no longer need it. A bucket that still holds files blocks deletion.")
        if site:
            lines.insert(-2, "Khi stack chạy xong, mở tab Outputs, đặt trang web và 404.html vào ./site rồi chạy lệnh tải lên bên dưới." if vi else
                         "When the stack is complete, open the Outputs tab, put your pages and 404.html in ./site and run the upload commands below.")
        return "\n".join(f"{n}. {line}" for n, line in enumerate(lines, 1))

    return (f"# CloudFormation\n\n## Tiếng Việt\n\n{steps(True)}\n\n## English\n\n{steps(False)}\n\n"
            f"## AWS CLI\n\n```\n{command}\n{upload}```\n\n"
            "cfn-lint.json: static check only, not a deployment test / chỉ là kiểm tra tĩnh, chưa phải deploy thử.\n"
            "Do not also apply the Terraform package: it would create everything twice / "
            "Không chạy thêm gói Terraform, nếu không mọi thứ sẽ bị tạo hai lần.\n")
