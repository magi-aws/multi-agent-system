"""Add review-pending TF projects for supported D01 blueprints, on the VM.

This compiler never approves semantic quality. Unsupported properties fail
closed instead of being dropped. Inputs and native proofs remain hash-bound;
the original D01 snapshots are immutable. No plan/apply/deploy is executed.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path


PROFILE = "magi.pending-writer.e01.2"
TF_SHA = "dbfef0be43ba2117481be510d3b83a2d8cdfa6ae7ec69c5aeb04b3947956ff7e"
AWS_SHA = "6d6a1e9d5392bca741afea107fb4dfc7043a8f433ad7bb9f6822dde1cbeec031"
BANK_SHA = "e791a9d6d338c2e7eceadad2d2cc9ea4ad6881a63425dc28c200e343f951e3f8"
HEADER = '''terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.36.0"
    }
  }
}
'''


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def file_sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(encode(value) + b"\n")


def literal(value):
    # JSON escaping alone does not escape HCL interpolation/directive syntax.
    if isinstance(value, str):
        value = value.replace("${", "$${").replace("%{", "%%{")
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def keys(value, allowed, required=()):
    if set(value) - set(allowed) or set(required) - set(value):
        raise ValueError("Unsupported or missing keys: " + str(sorted(value)))


class Writer:
    """Compile a small, explicit property subset; never infer a user fact."""

    def __init__(self, blueprint):
        if (blueprint["intent"] != "create" or blueprint["cloud"] != "aws"
                or blueprint["output_format"] != "terraform" or not blueprint["ready"]
                or any(blueprint[k] for k in ["observed_resources", "questions", "conflicts", "proposals"])):
            raise ValueError("Only ready, unambiguous create blueprints are supported")
        keys(blueprint["constraints"], ["response_format", "image_distribution"])
        self.gold = blueprint
        self.variables = {}
        self.references = {}
        self.blocks = []
        self.addresses = {}
        self.helpers = {}
        self.extra_bindings = {}
        self.lookups = {}

    def expr(self, value):
        if isinstance(value, list):
            return "[" + ", ".join(self.expr(item) for item in value) + "]"
        if not isinstance(value, dict):
            return literal(value)
        if "parameter" in value:
            keys(value, ["parameter", "type", "field"], ["parameter", "type"])
            name, kind = value["parameter"], value["type"]
            if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_-]*", name):
                raise ValueError("Invalid input identifier")
            if kind not in {"string", "number", "bool", "list(string)", "map(string)",
                            "object({name=string,type=string})"}:
                raise ValueError("Unsupported input type")
            if name in self.variables and self.variables[name] != kind:
                raise ValueError("Inconsistent input type")
            self.variables[name] = kind
            suffix = value.get("field")
            if suffix is not None and suffix not in {"name", "type"}:
                raise ValueError("Unsupported input member")
            return "var." + name + ("." + suffix if suffix else "")
        if "resource" in value:
            keys(value, ["resource", "attribute"], ["resource", "attribute"])
            return self.references[(value["resource"], value["attribute"])]
        if set(value) == {"merge"}:
            return "merge(" + ", ".join(self.expr(item) for item in value["merge"]) + ")"
        return "{" + ", ".join(literal(k) + " = " + self.expr(v) for k, v in value.items()) + "}"

    def reference(self, node):
        props, name = node["properties"], node["id"]
        if node["type"] == "ec2.vpc" and props == {"default": True}:
            self.blocks.append(f'data "aws_vpc" "{name}" {{\n default = true\n}}')
            self.references[(name, "id")] = f"data.aws_vpc.{name}.id"
            self.lookups[f"data.aws_vpc.{name}"] = {"owner": name, "selector": {"default": True}, "returns": "id"}
        elif node["type"] == "ec2.vpc" and set(props) == {"name"} and isinstance(props["name"], str):
            self.blocks.append(f'''data "aws_vpc" "{name}" {{
 filter {{
  name = "tag:Name"
  values = [{literal(props['name'])}]
 }}
}}''')
            self.references[(name, "id")] = f"data.aws_vpc.{name}.id"
            self.lookups[f"data.aws_vpc.{name}"] = {"owner": name,
                "selector": {"tag:Name": props["name"]}, "returns": "id"}
        elif node["type"] in {"ec2.vpc", "ec2.security_group"} and set(props) == {"id"}:
            self.references[(name, "id")] = self.expr(props["id"])
        else:
            raise ValueError("Unsupported external reference")

    def instance(self, node):
        props, name = node["properties"], node["id"]
        mappings = {"instance_type": "instance_type", "key_name": "key_name",
            "subnet": "subnet_id", "security_group_ids": "vpc_security_group_ids",
            "iam_instance_profile": "iam_instance_profile", "tenancy": "tenancy",
            "host_resource_group_arn": "host_resource_group_arn", "ebs_optimized": "ebs_optimized",
            "monitoring": "monitoring", "user_data": "user_data", "tags": "tags"}
        keys(props, [*mappings, "count", "image_id", "metadata_options", "root_block_device"],
             ["image_id", "instance_type"])
        count = props.get("count", 1)
        if type(count) is not int or count < 1:
            raise ValueError("Only positive fixed instance counts are supported")
        image = props["image_id"]
        if isinstance(image, dict) and "name_pattern" in image:
            keys(image, ["distribution", "most_recent", "name_pattern", "owner", "virtualization_type"],
                 ["most_recent", "name_pattern", "owner", "virtualization_type"])
            if image["owner"] != "Amazon" or image["most_recent"] is not True:
                raise ValueError("Unsupported AMI lookup")
            self.blocks.append(f'''data "aws_ami" "{name}" {{
 most_recent = true
 owners = ["amazon"]
 filter {{
  name = "name"
  values = [{literal(image['name_pattern'])}]
 }}
 filter {{
  name = "virtualization-type"
  values = [{literal(image['virtualization_type'])}]
 }}
}}''')
            ami = f"data.aws_ami.{name}.id"
            self.lookups[f"data.aws_ami.{name}"] = {"owner": name, "returns": "id",
                "selector": {"owners": ["amazon"], "most_recent": True,
                    "filters": {"name": image["name_pattern"],
                                "virtualization-type": image["virtualization_type"]}},
                "region": self.gold["region"], "bound_property": "image_id"}
        else:
            ami = self.expr(image)
        body = ["ami = " + ami]
        if count != 1:
            body.append("count = " + str(count))
        body += [native + " = " + self.expr(props[key]) for key, native in mappings.items() if key in props]
        if "security_group_ids" in props and "subnet" not in props:
            # A supplied SG may belong to a nondefault VPC. Bind an explicit
            # caller-selected subnet rather than assuming a default subnet.
            subnet = self.expr({"parameter": name + "_subnet_id", "type": "string"})
            groups = self.expr(props["security_group_ids"])
            subnet_address = f"data.aws_subnet.{name}_binding"
            groups_address = f"data.aws_security_group.{name}_binding"
            self.blocks.append(f'''data "aws_subnet" "{name}_binding" {{
 id = {subnet}
}}
data "aws_security_group" "{name}_binding" {{
 for_each = toset({groups})
 id = each.value
}}''')
            self.helpers[subnet_address] = {"owner": name, "property": "implementation_subnet_binding"}
            self.helpers[groups_address] = {"owner": name, "property": "existing_security_groups"}
            self.lookups[subnet_address] = {"owner": name, "selector": {"id": subnet}, "returns": "vpc_id"}
            self.lookups[groups_address] = {"owner": name, "selector": {"ids": groups}, "returns": "vpc_id"}
            self.extra_bindings[name] = "The caller supplies a subnet in the same VPC as every requested security group."
            body.append("subnet_id = " + subnet)
            body.append('lifecycle {\n precondition {\n condition = alltrue([for group in ' +
                groups_address + " : group.vpc_id == " + subnet_address + '.vpc_id])\n' +
                ' error_message = "The subnet and all supplied security groups must belong to the same VPC."\n }\n}')
        for block in ["metadata_options", "root_block_device"]:
            if block in props:
                keys(props[block], ["http_endpoint", "http_tokens"] if block == "metadata_options" else ["encrypted"])
                body.append(block + " {\n" + "\n".join(k + " = " + self.expr(v)
                    for k, v in props[block].items()) + "\n}")
        return "aws_instance", body

    def table(self, node):
        props = node["properties"]
        keys(props, ["name", "billing_mode", "hash_key", "attributes", "purpose"],
             ["name", "billing_mode", "hash_key", "attributes"])
        if props["billing_mode"] != "PAY_PER_REQUEST" or props.get("purpose") not in {None, "state_locking"}:
            raise ValueError("Unsupported table mode or purpose")
        body = ["name = " + self.expr(props["name"]), "billing_mode = \"PAY_PER_REQUEST\"",
                "hash_key = " + self.expr(props["hash_key"])]
        if len(props["attributes"]) != 1:
            raise ValueError("Only a single-key table is supported")
        attr = props["attributes"][0]
        keys(attr, ["name", "type"], ["name", "type"])
        body.append("attribute {\n name = " + self.expr(attr["name"]) +
                    "\n type = " + self.expr(attr["type"]) + "\n}")
        return "aws_dynamodb_table", body

    def bucket(self, node):
        props, name = node["properties"], node["id"]
        keys(props, ["name", "versioning", "encryption", "accidental_deletion_protection"], ["name"])
        body = ["bucket = " + self.expr(props["name"])]
        if "accidental_deletion_protection" in props:
            if props["accidental_deletion_protection"] is not True:
                raise ValueError("Unsupported deletion-protection state")
            body.append("lifecycle {\n prevent_destroy = true\n}")
        if "versioning" in props:
            if props["versioning"] is not True:
                raise ValueError("Unsupported versioning state")
            helper = f"aws_s3_bucket_versioning.{name}"
            self.helpers[helper] = {"owner": name, "property": "versioning"}
            self.blocks.append(f'''resource "aws_s3_bucket_versioning" "{name}" {{
 bucket = aws_s3_bucket.{name}.id
 versioning_configuration {{
  status = "Enabled"
 }}
}}''')
        if "encryption" in props:
            if props["encryption"] != "AES256":
                raise ValueError("Unsupported encryption mode")
            helper = f"aws_s3_bucket_server_side_encryption_configuration.{name}"
            self.helpers[helper] = {"owner": name, "property": "encryption"}
            self.blocks.append(f'''resource "aws_s3_bucket_server_side_encryption_configuration" "{name}" {{
 bucket = aws_s3_bucket.{name}.id
 rule {{
  apply_server_side_encryption_by_default {{
   sse_algorithm = "AES256"
  }}
 }}
}}''')
        return "aws_s3_bucket", body

    def security_group(self, node):
        props = node["properties"]
        keys(props, ["name", "vpc", "ingress", "egress", "tags"], ["name", "vpc", "ingress", "egress"])
        body = ["name = " + self.expr(props["name"]), "vpc_id = " + self.expr(props["vpc"])]
        if "tags" in props:
            body.append("tags = " + self.expr(props["tags"]))
        for ingress in props["ingress"]:
            keys(ingress, ["protocol", "from_port", "to_port", "source"],
                 ["protocol", "from_port", "to_port", "source"])
            if ingress["source"] not in {"any_ip", "any_ipv4"} or ingress["protocol"] != "tcp":
                raise ValueError("Unsupported ingress")
            lines = ["from_port = " + str(ingress["from_port"]),
                "to_port = " + str(ingress["to_port"]), "protocol = \"tcp\"",
                "cidr_blocks = [\"0.0.0.0/0\"]"]
            if ingress["source"] == "any_ip":
                lines.append("ipv6_cidr_blocks = [\"::/0\"]")
            body.append("ingress {\n" + "\n".join(lines) + "\n}")
        for egress in props["egress"]:
            keys(egress, ["destination", "protocol"], ["destination", "protocol"])
            if egress["protocol"] != "all" or egress["destination"] not in {"any", "any_ipv4"}:
                raise ValueError("Unsupported egress")
            text = 'egress {\n from_port = 0\n to_port = 0\n protocol = "-1"\n cidr_blocks = ["0.0.0.0/0"]\n'
            if egress["destination"] == "any":
                text += ' ipv6_cidr_blocks = ["::/0"]\n'
            body.append(text + "}")
        return "aws_security_group", body

    def build(self):
        nodes = self.gold["resources"]
        ids = [node["id"] for node in nodes]
        if len(set(ids)) != len(ids) or any(not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", name) for name in ids):
            raise ValueError("Invalid or duplicate graph node ID")
        for node in nodes:
            if node["operation"] == "reference":
                self.reference(node)
        kinds = {"ec2.instance": self.instance, "dynamodb.table": self.table,
                 "s3.bucket": self.bucket, "ec2.security_group": self.security_group}
        for node in nodes:
            if node["operation"] == "reference":
                continue
            if node["operation"] != "create" or node["type"] not in kinds:
                raise ValueError("Unsupported operation or resource")
            if any(dep not in ids for dep in node["depends_on"]):
                raise ValueError("Dangling graph dependency")
            # Created-node dependencies outside property bindings need an
            # explicit native scheduling mapping in a later profile.
            reference_ids = {item["id"] for item in nodes if item["operation"] == "reference"}
            if set(node["depends_on"]) - reference_ids:
                raise ValueError("Unsupported created-node scheduling dependency")
            kind, body = kinds[node["type"]](node)
            self.addresses[node["id"]] = kind + "." + node["id"]
            self.blocks.append(f'resource "{kind}" "{node["id"]}" {{\n' + "\n".join(body) + "\n}")
        provider = 'provider "aws" {\n'
        if self.gold["region"] is not None:
            provider += " region = " + literal(self.gold["region"]) + "\n"
        provider += "}\n"
        variables = "\n".join(f'variable "{name}" {{\n type = {kind}\n}}'
                              for name, kind in sorted(self.variables.items()))
        plan = {
            "version": PROFILE, "bindings": {"inputs": self.variables,
                "resources": self.addresses, "references": {key[0] + "." + key[1]: value
                    for key, value in self.references.items()}, "helpers": self.helpers,
                "provider": "hashicorp/aws = 6.36.0", "region": self.gold["region"],
                "additional_implementation_inputs": self.extra_bindings,
                "lookups": self.lookups,
                "named_vpc_lookup_policy": "Name tag exact match; lookup failure requires correcting the binding, never creating a replacement VPC."},
            "decisions": ["No value defaults are introduced for symbolic inputs.",
                "A missing fixed region uses the caller's normal AWS provider configuration.",
                "Only requested resources and the explicitly owned native helpers are emitted."],
            "checks": ["Compare all user requirements, blueprint facts and target behavior in fresh semantic review.",
                "Run pinned Terraform fmt, backend-disabled init and validate.",
                "Keep caller-owned IDs, AMIs, permissions and live availability unverified until supplied."],
            "semantic_review": "PENDING", "training_ready": False,
        }
        return HEADER + "\n" + provider + "\n" + variables + "\n\n" + "\n\n".join(self.blocks) + "\n", plan


def verify_manifest(root, name, pin=None):
    data = (root / name).read_bytes()
    if pin and sha(data) != pin:
        raise ValueError("Input manifest changed")
    for relative, expected in json.loads(data).items():
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root) or file_sha(path) != expected:
            raise ValueError("Input path/hash mismatch: " + relative)
    return sha(data)


def command(argv, cwd, env):
    result = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, timeout=150, check=False)
    return {"command": argv, "exit": result.returncode,
        "stdout": result.stdout.decode(errors="replace"), "stderr": result.stderr.decode(errors="replace"),
        "stdout_sha256": sha(result.stdout), "stderr_sha256": sha(result.stderr)}


def run(args):
    if os.geteuid() != 1000 or Path.home() != Path("/home/ubuntu"):
        raise ValueError("Run under the authorized VM user with its actual home")
    args.output = args.output.resolve()
    args.cache = args.cache.resolve()
    if not args.output.is_relative_to(Path("/home/ubuntu/magi-dataset-artifacts")) or not args.cache.is_relative_to(Path("/tmp")):
        raise ValueError("Separate VM artifact and temporary cache paths are required")
    bank = args.bank.resolve(strict=True)
    verify_manifest(bank, "content-manifest.json", BANK_SHA)
    seeds = {row["id"]: row for row in map(json.loads, (bank / "seeds.jsonl").read_bytes().splitlines())}
    parents, parent_pins = [], {}
    for shard in args.shard:
        shard = shard.resolve(strict=True)
        parent_pins[str(shard)] = verify_manifest(shard, "manifest.json")
        parents += list(map(json.loads, (shard / "records.jsonl").read_bytes().splitlines()))
    if len({row["id"] for row in parents}) != len(parents):
        raise ValueError("Duplicate parent ID")
    selected = {}
    for source in args.source:
        pair = sorted([row for row in parents if row["source"] == source], key=lambda row: row["language"])
        if len(pair) != 2 or [row["language"] for row in pair] != ["en", "vi"]:
            raise ValueError("Expected one EN/VI pair")
        facts = [{k: v for k, v in row["gold"].items() if k != "evidence"} for row in pair]
        if facts[0] != facts[1] or any(row["files"] for row in pair):
            raise ValueError("Parents disagree or already contain targets")
        selected[source] = (pair, *Writer(pair[0]["gold"]).build())
    terraform = Path("/tmp/av/bin/terraform")
    aws = list(Path("/tmp/mirror").rglob("terraform-provider-aws_v6.36.0_x5"))
    if file_sha(terraform) != TF_SHA or len(aws) != 1 or file_sha(aws[0]) != AWS_SHA:
        raise ValueError("Native tool pin mismatch")
    args.output.mkdir(parents=True, exist_ok=False)
    args.cache.mkdir(parents=True, exist_ok=False)
    credentials = args.cache / "empty-aws-config"
    credentials.write_text("")
    credentials.chmod(0o600)
    cli_config = args.cache / "terraform.tfrc"
    cli_config.write_text('provider_installation {\n filesystem_mirror {\n path = "/tmp/mirror"\n include = ["registry.terraform.io/hashicorp/aws"]\n }\n}\n')
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AWS_", "TF_", "HCP_", "TFC_"))}
    env.update(PATH="/tmp/av/bin:/usr/bin:/bin", CHECKPOINT_DISABLE="1",
        AWS_EC2_METADATA_DISABLED="true", AWS_SHARED_CREDENTIALS_FILE=str(credentials),
        AWS_CONFIG_FILE=str(credentials), TF_CLI_CONFIG_FILE=str(cli_config))
    context = {"version": PROFILE, "bank_manifest_sha256": BANK_SHA,
        "parent_manifests": parent_pins, "script_sha256": file_sha(Path(__file__)),
        "tools": {"terraform": TF_SHA, aws[0].name: AWS_SHA},
        "environment": {"ambient_aws_tf_settings_removed": True, "real_home_preserved": True,
            "aws_credentials_config_sha256": file_sha(credentials),
            "terraform_cli_config_sha256": file_sha(cli_config)}}
    records, proofs = [], []
    for source, (pair, code, plan) in selected.items():
        project = args.output / "code" / source
        project.mkdir(parents=True)
        (project / "main.tf").write_text(code)
        logs = [command([str(terraform), "fmt", "main.tf"], project, env)]
        for argv in [[str(terraform), "fmt", "-check"],
            [str(terraform), "init", "-input=false", "-backend=false", "-plugin-dir=/tmp/mirror"],
            [str(terraform), "validate", "-json"]]:
            if logs[-1]["exit"]:
                break
            logs.append(command(argv, project, env))
        files = {"main.tf": (project / "main.tf").read_text()}
        valid = len(logs) == 4 and not any(row["exit"] for row in logs)
        valid = valid and json.loads(logs[-1]["stdout"])["valid"] is True
        bound = {**context, "project_sha256": {name: sha(value.encode()) for name, value in files.items()},
            "plan_sha256": sha(encode(plan)), "original_unformatted_sha256": sha(code.encode()),
            "source_sha256": sha(encode(seeds[source])),
            "parents": {row["id"]: {"record_sha256": sha(encode(row)),
                "student_sha256": sha(encode(row["student"])), "blueprint_sha256": sha(encode(row["gold"]))} for row in pair}}
        proof = {"status": "PASS" if valid else "FAIL", "scope": "STATIC_CONFIGURATION_ONLY",
            "context": bound, "context_sha256": sha(encode(bound)), "commands": logs,
            "semantic_review": "PENDING", "training_ready": False, "finished": datetime.now(UTC).isoformat()}
        proof_path = args.output / "native" / (source + ".json")
        save(proof_path, proof)
        proofs.append({"source": source, "status": proof["status"], "path": str(proof_path.relative_to(args.output))})
        original = seeds[source]["files"]
        patches = [{"op": "remove", "path": "/" + name.replace("~", "~0").replace("/", "~1")}
                   for name in original if name not in files]
        patches += [{"op": "replace" if name in original else "add",
            "path": "/" + name.replace("~", "~0").replace("/", "~1"), "value": value} for name, value in files.items()]
        for row in pair:
            record = {"id": row["id"], "source": source, "language": row["language"],
                "origin": "controller_compiled_code_candidate", "parent_record_sha256": sha(encode(row)),
                "student": row["student"], "gold": row["gold"], "files": files, "plan": plan,
                "native_proof": str(proof_path.relative_to(args.output)), "native_proof_sha256": file_sha(proof_path),
                "source_alignment": {"prior": row["alignment"], "reference_to_candidate_patch": patches},
                "review_status": "PENDING", "training_ready": False}
            records.append(record)
            save(args.output / "input" / (row["id"] + ".json"), row["student"])
            save(args.output / "blueprint" / (row["id"] + ".json"), row["gold"])
            save(args.output / "plan" / (row["id"] + ".json"), plan)
        print(json.dumps({"source": source, "native": proof["status"], "rows": len(pair), "semantic": "PENDING"}), flush=True)
    if file_sha(terraform) != TF_SHA or file_sha(aws[0]) != AWS_SHA:
        raise ValueError("Native executable changed during the batch")
    (args.output / "records.jsonl").write_bytes(b"".join(encode(row) + b"\n" for row in records))
    save(args.output / "summary.json", {"version": PROFILE, "projects": len(selected), "records": len(records),
        "native_pass_projects": sum(row["status"] == "PASS" for row in proofs), "proofs": proofs,
        "model_api_calls": 0, "semantic_review": "PENDING", "training_ready": False,
        "creator": "root_assistant_and_deterministic_compiler", "context": context})
    # Provider caches/binaries are deliberately outside the handoff manifest.
    manifest = {str(path.relative_to(args.output)): file_sha(path) for path in args.output.rglob("*")
        if path.is_file() and ".terraform" not in path.relative_to(args.output).parts}
    save(args.output / "content-manifest.json", manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bank", type=Path, required=True)
    parser.add_argument("--shard", type=Path, action="append", required=True)
    parser.add_argument("--source", action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
