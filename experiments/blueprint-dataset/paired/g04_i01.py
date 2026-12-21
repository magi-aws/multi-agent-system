"""Offline, exclusion-only G04 triage of the exact I01 snapshot.

Replay with python -B g04_i01.py [new-output-directory]. All observations are
tied to these inputs. Never pass this sidecar to a student or a training loader.
"""
import argparse
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
import re

import yaml

from expansion import BANK, OUT, WORK
from iacgen_exclusion import (
    REVISION, compare, csv_rows, lines, normalized, program, read, save, sha,
    shapes, table, user_text, verify_manifest,
)
import iacgen_exclusion

I01 = OUT.parent / "iacgen-exclusion-20261221-i01"
D01, D02 = OUT / "paired-d01", OUT / "paired-d02"
PILOT = WORK / "g02_first"
G02 = WORK / "g02_triage/triage.json"
PINS = {
    "i01": "0364054b16501a27bb429d27b389970a4bd3a75417de09ef0db5fea71c42d7b7",
    "bank": "e791a9d6d338c2e7eceadad2d2cc9ea4ad6881a63425dc28c200e343f951e3f8",
    "d01": "383a4b89dc75fc6198239f149e060f34ccb204c2cdb841f4fa69a2ca0523fc6f",
    "d02": "5826a17f33f3a5ecace44f1dc9cb912dcd50dae978eb8b24bd32f9fd2a91d37b",
    "dialog": "3c74848aee4ab52de150ebfe67e1232fee2ad3a942589140e5c1581d08a83644",
    "positive": "6286ab4bf3374ed052ef8136f2c3724cc7c26a421a3ba7be2350342c35431135",
    "g02": "16177f4651dd85630f8b259568fa3ee4ea7addb17f8f31edc8d43858d20a34f8",
}

# Analyst observations on complete source files, with draft exceptions below.
LOCAL = {
    "cfn-02e5a37c95d2456a": "StackSet execution role trusts a parameterized administration role ARN. Inline grants include stack and dashboard changes, SNS, KMS and scoped SSM reads.",
    "cfn-2a3b0c8c76cb54e2": "StackSet administration role trusts CloudFormation. Its single policy assumes the named execution role across accounts. Exports the role ARN.",
    "cfn-144bc35ba81feb56": "Peering accepter JSON. Split the 12-digit peer list for AWS principals, grant AcceptVpcPeeringConnection, tag with stack name and output ARN. Same normalized document as the YAML sibling.",
    "cfn-95e39a2b112d08c6": "Peering accepter YAML. Split the 12-digit peer list for AWS principals, grant AcceptVpcPeeringConnection, tag with stack name and output ARN. Same normalized document as the JSON sibling.",
    "cfn-36da162ef1887e73": "One t4g.nano, arm64 SSM image, 32 GiB root disk, PT5M signal and httpd/hup init metadata. UserData signals without invoking cfn-init. KeyName is sample.",
    "cfn-43ef7c0d57d03cc1": "Amazon Linux, t3.medium default, supplied subnet/key/profile, SSH 22. RPM CloudWatch agent with memory/swap metrics, config reload and PT15M signal.",
    "cfn-c8b4dabad081ce6f": "Ubuntu 22.04, t3.medium default, supplied subnet/key/profile, SSH 22. DEB CloudWatch agent and pip bootstrap, memory/swap metrics and PT15M signal.",
    "cfn-70d1858fa5957345": "Ubuntu 22.04, t2.small default, supplied subnet/key, SSH 22. Installs cfn-hup under systemd with metadata hook and PT10M signal.",
    "cfn-55dd5b546161cdc2": "Inline Python 3.12 greeting, 128 MiB and 10 seconds. Four managed policies, ENV and UTC TZ. Handler path and environment are required inputs with nonnumeric final characters.",
    "cfn-6e5f06cae838b990": "Amazon Linux 2 via SSM, t3.small default, SSH 22, supplied key, first supplied subnet and group ID. Outputs instance ID, AZ, public DNS and IP. No web bootstrap, ephemeral disk or EIP.",
    "cfn-eaf7285396989772": "Amazon Linux 2 via SSM, t2.nano default, supplied key and first supplied subnet. SSH group by Ref, /dev/sdc ephemeral0 and public DNS output.",
    "cfn-a2b055e949e22b51": "Single private encrypted MyDB, MySQL db.t3.small with storage 5, retention 7, managed password and Snapshot on deletion and replacement. Fixed username and DB name, JDBC output.",
    "tf-ce2a914100a363d7": "Only a VPC. Provider region and CIDR are variables, both DNS flags true, explicit Name from vpc_name wins over tags. No application or subnet graph.",
    "tf-e484b77c066dc2f4": "Only preferealty-vpc at 10.0.0.0/16 with both DNS flags and default tenancy. Static Name, no application graph.",
    "tf-e35432ea355fcc7e": "One VPC with default tenancy and one subnet bound to it. Separate CIDR variables and the same Environment, Project_ID and Project_Name tags on both.",
    "tf-e4797708037e629f": "Looks up an existing VPC by Name. Three private subnets in eu-west-2a/b/c via cidrsubnet with 3 extra bits and indices 5/6/7. Requested /27 depends on a /24 parent. Caller tags can override Name.",
    "tf-2d20d1ca043bd534": "TF parent has ALB and task groups with public dual-stack ingress. Only the derived CFN edit hits. It has a 443 frontend and a group-restricted task rule, dual-stack egress and an existing VPC parameter.",
    "tf-9330f7f130de6fe2": "TF parent uses named VPC and public subnet lookups with open 5432. Only the derived CFN target hits. It takes a VPC and two subnet IDs, leaves names automatic and limits 5432 to 10.44.8.0/24.",
}

# Prompt and reference facts are kept separate where they diverge. No execution.
REMOTE = {
    6: "EC2 plus SG. Sample description mentions SSH but WebServer installs httpd, allows TCP 80 from MyIP and outputs a URL. Instance types limited to t2.micro and t3.micro.",
    7: "SSM-managed EC2, regional AMI, profile and SG. VPC 10.0.0.0/16 tagged stack=production.",
    10: "Ephemeral EC2 sample. Template creates a new key pair and omits subnet selection for default placement. AL2 SSM, SSH, /dev/sdc ephemeral0 and DNS output.",
    12: "Default-placement SSH EC2 plus allocated EIP and EIPAssociation. SSM AL2, t3.small default, IP in UserData and output.",
    13: "Apache init, hup and five-minute signal requested. Same unusual LaunchConfig hook path and signal-only UserData. No key input or KeyName.",
    14: "One ENI with secondary count 2 and two EIP associations. VPC 10.0.0.0/16 tagged stack=production.",
    32: "Generic Lambda sample prompt. Reference supplies prod by default and fixes index.handler despite defining lambda_handler in the inline code.",
    34: "Private MySQL with io1 storage, subnet group and internal 3306. Intent checks both DNS flags on a VPC named RDS VPC, plus two subnets and DB class.",
    35: "Public subnet pair with routing and MySQL. Snapshot policies and seven-day retention, but public access, db.t3.micro and 20 default storage, explicit secret and network.",
    36: "Prompt asks db.t3.micro and two subnets. Reference has db.t3.small and no VPC/subnets. Adds MySQL 8.0.36, parameter group, DB name and username inputs.",
    44: "Four mapped /24 subnets, two public and two private, two NAT gateways and ACLs. VPC CIDR from mapping, Name parameter plus Application and Network tags.",
    55: "VPC and attached SG. Intent checks both DNS flags. CIDR fixed to 10.0.0.0/16 and name derived from stack.",
    58: "Stack-named VPC 10.0.0.0/16 plus EFS mount target, three alarms and backup resources.",
    61: "Private hosted zone defaults to www.example.com and references a stack-named VPC at 10.0.0.0/16.",
    62: "Aurora MySQL pair of db.t3.large instances with cluster and DB parameter groups. VPC 10.0.0.0/16 named Aurora VPC.",
    63: "Aurora MySQL with two db.t3.large instances and error log export. VPC 10.0.0.0/16 named Aurora VPC.",
    65: "Hello World Lambda with basic execution policy, Node.js 20.x, index.handler, 128 MiB and 30 seconds.",
    66: "CIDR parameter but fixed CloudWatchEC2AutoAlarmDemo name. Creates a public subnet, IGW and routes.",
    69: "Stack-named VPC 10.0.0.0/16 plus SG, S3 bucket policy and deletion-protected DynamoDB table.",
    70: "Four subnet CIDR parameters and two NAT gateways. Both private AZ expressions end in a. VPC has CIDR and Name inputs but prescribed AppName and restricted Env tags.",
    72: "Stack-named VPC 10.0.0.0/16 with Ubuntu code-server, CloudFront distribution and cache policy.",
    80: "Bedrock service trust restricted by account and agent ARN. Inline model and Lambda invocation permissions.",
    88: "Service Catalog principal with S3 and Lambda managed grants. Includes stack and SNS actions alongside IAM management and function lifecycle.",
    96: "CIDR and Name default to 172.31.0.0/16 and bpartners. Default tenancy, quoted DNS flags. Adds three subnets, internal ALB, ECR and SSM parameters.",
    97: "Weekly Organizations reporting via Python 3.8 Lambda, cross-account role, encrypted S3 and Glue crawler.",
    101: "VPC 10.0.0.0/16 tagged stack=production, conditional flow logs at interval 600 to S3 and bucket policy.",
    103: "VPC 10.0.0.0/16 tagged Workload=Security-CW-Lab, Apache/PHP EC2, IAM profile and protected log bucket.",
    104: "VPC 172.31.0.0/16 named from stack with six EC2 instances including scheduler admin, plus internet routing.",
    105: "SSM and EC2 service principals. PassRole and SNS Publish inline plus managed automation and monitoring policies.",
    120: "EB-VPC at 10.20.0.0/16, two subnets and Fargate Batch jobs fed by SQS through Pipes.",
    132: "VPC 10.0.0.0/16 tagged stack=production. EC2 Batch BEST_FIT with m5.large, queue, job definition and S3 workflow.",
    133: "New production-tagged VPC and subnet, t2.micro with Apache/PHP web content and TCP 80.",
    134: "Node.js runtime choice, event key echo, 256 MiB, 4 seconds and separate log policy.",
    150: "VPC 10.0.0.0/16 tagged stack=production. Two subnets with Redis, SSM instance and two groups.",
    152: "Aurora MySQL and proxy. Mapped 172.31.0.0/16, default tenancy, three new private /24s in region a/b/c. Lambda and DB groups with 3306 and broader ingress. RDS trusts for secrets and monitoring.",
}
AMBIGUOUS = {
    53: "EMR Serverless, S3 and logs. The Resource entries both use a wildcard but the duplicate key is invalid.",
    64: "Web server with public and private networking. AZ selection malformed.",
    99: "Two-AZ NAT network. Repeated stack output with the same reference.",
    138: "Apache/PHP lab with S3 and DynamoDB. AZ selection malformed.",
    142: "SSM with Linux and Windows scaling groups. AZ selection malformed.",
    144: "Private and public networking with NAT and SSM instances. AZ selection malformed.",
    146: "Image recognition and SMS workflow. Stack-qualified and literal policy names conflict.",
}

# Case-specific evidence for overlap beyond conventional service fields.
FOLLOW_UP = {
    ("cfn-36da162ef1887e73", 13): ("close_variant", "Only KeyName differs in the normalized document. Even the stale hook path agrees."),
    ("cfn-eaf7285396989772", 10): ("close_variant", "Same unusual SSH default 198.162.1.0/0, type list, group, mapping and output. Changes confined to key creation and subnet choice."),
    ("cfn-55dd5b546161cdc2", 32): ("close_variant", "Identical inline body, role, policy list and outputs. Only handler binding, handler input and environment default differ."),
    ("cfn-6e5f06cae838b990", 6): ("sample_family", "Same filename stem, long sample description and SSM AMI. Actual ingress, bootstrap, outputs and parameter constraints diverge."),
    ("cfn-6e5f06cae838b990", 10): ("sample_family", "Shared AMI, instance-type enumeration overlap and SSH pattern explain token hit. Local lacks ephemeral mapping and key creation."),
    ("cfn-6e5f06cae838b990", 12): ("sample_family", "Shared type list vocabulary, SSH pattern, AMI and instance ID output. Only benchmark has EIP graph."),
    ("cfn-a2b055e949e22b51", 36): ("sample_family", "MyDB, Snapshot pair, seven matching property values and JDBC composition warrant retention even with different inputs and parameter group."),
    ("cfn-a2b055e949e22b51", 35): ("stem_followup", "Same filename stem and snapshot intent. Public access, subnet graph, defaults and credentials differ."),
    ("tf-ce2a914100a363d7", 55): ("partial_constraint", "Intent file 55A checks exactly the shared DNS flags. Local VPC lacks the requested SG and differs in name and CIDR binding."),
    ("tf-ce2a914100a363d7", 34): ("partial_constraint", "DNS flags align with intent 34A. Local lacks the DB, subnet and SG constraints of 34B-D."),
    ("tf-ce2a914100a363d7", 70): ("partial_constraint", "CIDR and Name inputs align, but a free-form tag merge differs from fixed tag keys. No local subnet or NAT graph."),
    ("tf-e4797708037e629f", 152): ("partial_constraint", "Three private subnets in a/b/c align in count and suffix only. Existing lookup and requested /27 arithmetic differ from a new mapped network."),
    ("tf-2d20d1ca043bd534", 152): ("partial_constraint", "Two related groups but front-to-task edit differs from Lambda-to-DB trust and port scope."),
    ("tf-9330f7f130de6fe2", 152): ("partial_constraint", "DB subnet group plus SG, but two existing subnets and restricted PostgreSQL ingress differ from new three-subnet Aurora/proxy graph."),
}
SCENARIOS = {
    "inspect": "Describe attached template only.",
    "baseline_adoption": "Adopt the entire attachment including parameters, defaults, outputs and notation.",
    "complete": "Create the specified VPC.",
    "translation": "Vietnamese VPC request.",
    "followup": "User supplies infra_id as output name.",
    "correction": "User replaces old_id with infra_id.",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def local_inputs():
    """Reconstruct the scanned inventory from the VM packet manifests."""
    inputs, descendants = {}, {}

    def add(key, source, fmt, cohort, kind, request, files, scenario, language, context):
        require(key not in inputs and len(files) <= 1, key)
        filename, code = next(iter(files.items())) if files else (None, "")
        inputs[key] = dict(source=source, fmt=fmt, cohort=cohort, kind=kind,
                           request=request, filename=filename, code=code,
                           scenario=scenario, language=language, context=context)

    for seed in lines(BANK / "seeds.jsonl"):
        sid = seed["id"]
        add("bank:" + sid, sid, seed["source_format"], "bank", "reference",
            (seed["source_request"] or {}).get("input", ""), seed["files"], "bank",
            "en" if seed["source_request"] else "", seed["provenance"]["source_code_sha256"])

    def case(row, student, files, draft):
        key, source = row["id"], row["source"]
        fmt = row["gold"]["output_format"] if draft else row["format"]
        ready = row["gold"]["ready"] if draft else row["ready"] == "True"
        require(key not in descendants and ready == bool(files), key)
        cohort = "draft" if draft else "published"
        descendants[key] = dict(id=key, source=source, cohort=cohort, format=fmt,
                                scenario=row["scenario"], language=row["language"], ready=ready)
        for kind, content in [("request", {}), ("attachment", student["files"]), ("target", files)]:
            if content or kind == "request":
                add(("pilot:" if draft else "case:") + key + ":" + kind, source, fmt, cohort,
                    kind, user_text(student), content, row["scenario"], row["language"],
                    shapes.bp.digest(student))

    for folder in (D01, D02):
        for row in csv_rows(folder / "index.csv"):
            root = folder / row["code"]
            files = {str(p.relative_to(root)): p.read_bytes().decode()
                     for p in root.rglob("*") if p.is_file()} if row["code"] else {}
            case(row, read(folder / row["input"]), files, False)
    for batch in ("dialog", "positive"):
        for row in lines(PILOT / batch / "records.jsonl"):
            case(row, row["student"], row["files"], True)
    return inputs, descendants


def signature(key, entry):
    identity = dict(id=key, cohort=entry["cohort"], kind=entry["kind"])
    if entry["cohort"] == "iacgen":
        identity["path"] = entry["filename"]
    else:
        identity["source"] = entry["source"]
        if entry["filename"]:
            identity["file_hashes"] = {entry["filename"]: sha(entry["code"].encode())}
    if entry["filename"]:
        identity["template"] = shapes.template(entry["filename"])
    return program(entry["code"], entry["fmt"], entry["request"], **identity)


def benchmark_inputs():
    result = {}
    original = csv_rows(I01 / "source/Data/iac_with_difficulty_levels.csv")
    for row, record in zip(original, lines(I01 / "benchmark-records.jsonl"), strict=True):
        key = "iacgen:" + row["row_number"]
        code = (I01 / "source" / record["path"]).read_bytes()
        require(record["id"] == key and record["prompt"] == row["prompt"]
                and record["path"] == row["ground_truth_path"].replace("\\", "/")
                and record["role"] == "evaluation_exclusion_only"
                and record["sha256"] == sha(code), key)
        result[key] = dict(cohort="iacgen", kind="benchmark", fmt="cloudformation",
                           request=record["prompt"], filename=record["path"], code=code.decode())
    return result


def replay(inputs, benchmarks):
    """Compare all 570 x 153 pairs and check the exact scores, not just totals."""
    signatures = {k: signature(k, v) for k, v in (inputs | benchmarks).items()}
    pinned = read(I01 / "analysis/programs.json")
    require(len(pinned) == len(signatures) == 723, "program inventory")
    for meta in pinned:
        require(signatures[meta["id"]][0] == meta, "program changed " + meta["id"])
    leads = csv_rows(I01 / "analysis/leads.csv")
    by_pair = {(row["local"], row["benchmark"]): row for row in leads}
    require(len(by_pair) == len(leads) == 348, "lead inventory")
    for bid in benchmarks:
        for key in inputs:
            match = compare(signatures[key], signatures[bid])
            row = by_pair.pop((key, bid), None)
            require(bool(row) == bool(match), (key, bid))
            if not row:
                continue
            require(row["source"] == inputs[key]["source"] and row["full_code_match"] == "False"
                    and row["reasons"] == ";".join(match["reasons"])
                    and row["cross_format"] == str(match["cross_format"])
                    and all(float(row[col]) == match[name] for col, name in [
                        ("fields_jaccard", "fields"), ("field_containment", "containment"),
                        ("code_jaccard", "code"), ("request_jaccard", "request")]), (key, bid))
    require(not by_pair, "missing lead")
    return leads, signatures


@lru_cache(None)
def document(code):
    return normalized(yaml.load(code, Loader=shapes.ShapeLoader))


def differences(a, b, path=""):
    """Changed paths after intrinsic expansion. Lists are compared as units."""
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(a.keys() | b.keys()):
            sub = path + "/" + key.replace("~", "~0").replace("/", "~1")
            if key not in a or key not in b:
                yield sub
            else:
                yield from differences(a[key], b[key], sub)
    elif shapes.bp.digest(a) != shapes.bp.digest(b):
        yield path


def shared_properties(left, right):
    """Identify equal CFN property subtrees on individual same-type resources.

    Intrinsic references are compared syntactically, without resolving their
    targets. A shared expression can still bind to different parameter values.
    """
    for lid, local in left["Resources"].items():
        for rid, remote in right["Resources"].items():
            if local["Type"] != remote["Type"]:
                continue
            a, b = local.get("Properties", {}), remote.get("Properties", {})
            equal = [k for k in sorted(a.keys() & b.keys())
                     if shapes.bp.digest(a[k]) == shapes.bp.digest(b[k])]
            if equal:
                yield lid + "/" + rid + "=" + ",".join(equal)


def review_pair(row, inputs, remote, signatures):
    key, bid, sid = row["local"], row["benchmark"], row["source"]
    entry = inputs[key]
    num = int(bid.split(":")[1])
    cross = entry["fmt"] != "cloudformation"
    left, right = signatures[key], signatures[bid]
    shared = left[1] & right[1]
    label, reason = FOLLOW_UP.get((sid, num), ("common_fields", {
        "terraform": "Network fields overlap. Workload, resource scope or bindings differ.",
        "cloudformation": "Shared service properties with distinct configuration or permissions.",
    }[entry["fmt"]]))
    if entry["scenario"] == "bank":
        task = "Original HCL request." if cross else "Code-only reference without a request."
    elif entry["cohort"] == "draft":
        task = ("Existing groups. Change only Tasks ingress 8080 to 8443."
                if entry["scenario"] == "edit" else "Create only Ledger subnet and security groups.")
    elif entry["scenario"] == "edit":
        task = ("Add only infra_id output." if cross else "Add only Managed by Platform role description.")
    else:
        task = SCENARIOS[entry["scenario"]]
    paths, equal = [], []
    if not cross:
        a, b = document(entry["code"]), document(remote[bid]["code"])
        paths = list(differences(a, b))
        equal = list(shared_properties(a, b))
        require(paths, "Unexpected normalized template match")
    return dict(**row, local_code_sha256=left[0]["raw"], benchmark_code_sha256=right[0]["raw"],
                user_text_sha256=sha(entry["request"].encode()), context_digest=entry["context"],
                prompt_sha256=sha(remote[bid]["request"].encode()), scenario=entry["scenario"],
                language=entry["language"], request_scope=task, local_evidence=LOCAL[sid],
                benchmark_evidence=REMOTE[num], finding=label, reason=reason,
                shared_fields=" ".join(f"{kind}.{name}*{n}" for (_, kind, name), n in sorted(shared.items())),
                changed_paths=" ".join(paths) if paths else "N/A cross-format",
                same_property_expressions=" ".join(equal) if not cross else "N/A cross-format",
                translation_unresolved=cross or sid.startswith("tf-"),
                action="inherit all holds", eligible=False)


def additional_stems(inputs, remote, leads):
    seen = {(row["local"], row["benchmark"]) for row in leads}
    for key, entry in inputs.items():
        if not entry["filename"] or entry["fmt"] != "cloudformation":
            continue
        for bid, case in remote.items():
            if (key, bid) in seen:
                continue
            if Path(entry["filename"]).stem.casefold() == Path(case["filename"]).stem.casefold():
                yield dict(source=entry["source"], local=key, benchmark=bid, reasons="same_stem")


def verify_pins():
    for key, path in [("i01", I01), ("d01", D01), ("d02", D02)]:
        verify_manifest(path, "metadata/content-manifest.json", PINS[key])
    verify_manifest(BANK, "content-manifest.json", PINS["bank"])
    for batch in ("positive", "dialog"):
        verify_manifest(PILOT / batch, "manifest.json", PINS[batch])
    require(sha(G02.read_bytes()) == PINS["g02"], "G02 pin")
    report = read(I01 / "analysis/report.json")
    require(report["revision"] == REVISION, "I01 revision")
    require(report["parsers"] == dict(hcl2=shapes.hcl2.__version__, yaml=yaml.__version__),
            "parser versions")
    require(report["shape_helper_sha256"] == sha(Path(shapes.__file__).read_bytes())
            and report["script_sha256"] == sha(Path(iacgen_exclusion.__file__).read_bytes()),
            "I01 replay helpers")
    return report


def ambiguity_rows(inputs, remote, signatures):
    """Locate duplicate keys on syntax nodes without constructing a mapping."""
    rows = []
    for record in read(I01 / "controller-review/parse-diagnoses.json"):
        bid = record["id"]
        number = int(bid.split(":")[1])
        benchmark = signatures[bid]
        meta = benchmark[0]
        require(record["sha256"] == meta["raw"] and record["error"] == meta["error"], bid)
        code = remote[bid]["code"]
        locations = []
        if record["error"] == "DuplicateKey":
            node = yaml.compose(code, Loader=yaml.SafeLoader)
            detail, = record["duplicate_keys"]
            parts = detail["path"].split("/")[1:]
            for part in parts[:-1]:
                if isinstance(node, yaml.SequenceNode):
                    node = node.value[int(part)]
                else:
                    node, = [v for k, v in node.value if k.value == part]
            locations = [k.start_mark.line + 1 for k, _ in node.value if k.value == parts[-1]]
            require(locations == detail["lines"], bid)
        else:
            locations = [i for i, line in enumerate(code.splitlines(), 1)
                         if "!GetAZs]" in line and "!Select" in line]
            require(locations[0] == record["line"] - 1, bid)
        maxima = {}
        for idx, kind in [(2, "code"), (3, "request")]:
            scores = {key: shapes.similarity(signatures[key][idx], benchmark[idx]) for key in inputs}
            peak = max(scores.values())
            maxima[kind] = dict(jaccard=peak, local=[k for k in scores if scores[k] == peak])
        rows.append(dict(id=bid, prompt_theme=AMBIGUOUS[number], path=record["path"],
                         sha256=meta["raw"], error=meta["error"], duplicate_keys=record["duplicate_keys"],
                         source_lines=locations, parser_line=record.get("line"), comparisons=len(inputs),
                         highest_token_scores=maxima, raw_match=False, scope="raw and token only",
                         resolution="unresolved", template_changed=False, valid_reference_claimed=False))
    require(len(rows) == 7, "Ambiguous reference coverage")
    return rows


def benchmark_rows(remote, signatures, counts):
    intents = defaultdict(dict)
    for path in sorted((I01 / "source/Data/user_intent").glob("*.yaml")):
        match = re.fullmatch(r"row_(\d+)[A-Z]*", path.stem)
        if match:
            intents["iacgen:" + match[1]][path.name] = sha(path.read_bytes())
    rows = []
    for coverage in csv_rows(I01 / "analysis/coverage.csv"):
        bid = coverage["id"]
        entry, meta = remote[bid], signatures[bid][0]
        number = int(bid.split(":")[1])
        require(int(coverage["leads"]) == counts[bid] and int(coverage["comparisons"]) == 570
                and ("error" in meta) == (number in AMBIGUOUS), bid)
        rows.append(dict(id=bid, filename=entry["filename"], prompt_sha256=sha(entry["request"].encode()),
                         code_sha256=meta["raw"], normalized_sha256=meta.get("intrinsic_normalized"),
                         resource_declarations=meta.get("declarations"), leads=counts[bid],
                         comparisons=570, parsed="error" not in meta, intent_files=intents[bid],
                         observation=REMOTE.get(number, AMBIGUOUS.get(number, "No I01 lead. Screen only."))))
    return rows


def source_rows(leads, extras):
    prior = read(G02)["sources"]
    rights = {v["source"]: v for v in csv_rows(D01 / "source-rights.csv")}
    sources = {}
    for record in csv_rows(I01 / "analysis/source-dispositions.csv"):
        sid = record["source"]
        g02, grant = prior[sid], rights[sid]
        hits = [r for r in leads if r["source"] == sid]
        additional = [r for r in extras if r["source"] == sid]
        require(int(record["iacgen_leads"]) == len(hits) and grant["eligible"] == "False"
                and record["existing_disposition"] == record["recommended_disposition"]
                == g02["disposition"], sid)
        labels = Counter(r["finding"] for r in hits)
        if not hits:
            action = "no_lead_keep_pending"
        elif g02["disposition"].startswith("exclude_"):
            action = "retain_exclusion"
        elif any(r["translation_unresolved"] for r in hits):
            action = "hold_cross_format"
        else:
            action = "retain_repository_hold"
        sources[sid] = dict(source=sid, prior_group=g02["prior_group"], disposition=g02["disposition"],
                            g02_evidence=g02["observation"], repository=grant["repository"],
                            grant=grant["status"], grant_comparison=grant["comparison"],
                            i01_action=action, i01_leads=len(hits), additional_stems=len(additional),
                            benchmarks=" ".join(sorted({r["benchmark"] for r in hits})),
                            findings=" ".join(f"{k}={v}" for k, v in sorted(labels.items())),
                            observation=LOCAL.get(sid, "No lead under I01 thresholds. No semantic clearance."),
                            split="pending", eligible=False, training_ready=False)
    require(set(sources) == set(prior) == set(rights), "source holds")
    return sources


def bind_descendants(descendants, sources):
    pinned = csv_rows(I01 / "analysis/descendants.csv")
    require(len(pinned) == len(descendants) == 264, "descendant inventory")
    for row in pinned:
        child = descendants[row["id"]]
        require(child["source"] == row["source"] and
                child["cohort"] == row["scope"].split("_")[0], row["id"])
        parent = sources[child["source"]]
        child.update({key: parent[key] for key in ["prior_group", "disposition", "grant", "i01_action",
                                                   "split", "eligible", "training_ready"]})


def run(folder):
    report = verify_pins()
    inputs, descendants = local_inputs()
    remote = benchmark_inputs()
    leads, signatures = replay(inputs, remote)
    extra = list(additional_stems(inputs, remote, leads))
    # Preserve the original screen's disposition separately from our triage.
    for row in leads:
        row["i01_disposition"] = row.pop("disposition")
    reviewed = [review_pair(row, inputs, remote, signatures) for row in leads]
    additions = [review_pair(row, inputs, remote, signatures) for row in extra]
    sources = source_rows(reviewed, additions)
    bind_descendants(descendants, sources)
    for pair in reviewed + additions:
        parent = sources[pair["source"]]
        pair.update(disposition=parent["disposition"], grant=parent["grant"])
    by_benchmark = Counter(r["benchmark"] for r in reviewed)
    ambiguities = ambiguity_rows(inputs, remote, signatures)
    catalog = benchmark_rows(remote, signatures, by_benchmark)
    local_counts = Counter(e["cohort"] + "/" + e["kind"] for e in inputs.values())
    require(local_counts == report["local_by_cohort_kind"] and len(remote) == 153
            and len(inputs) == 570 and len(sources) == 78, "coverage")
    require(set(LOCAL) == {r["source"] for r in reviewed} and
            set(REMOTE) == {int(k.split(":")[1]) for k in by_benchmark}, "review observations")
    readiness = Counter(r["cohort"] + "/" + r["format"] + "/" +
                        ("inspect" if r["scenario"] == "inspect" else "ready" if r["ready"] else "blocked")
                        for r in descendants.values())
    result = dict(
        version="magi.g04.i01.triage.1", role="evaluation_exclusion_only", revision=REVISION,
        analyst_context="01a2984f-5213-7fa0-93e7-fbb690b41b55",
        analyst_context_source="Coordinator spawn_agent completion item_9, usage-guard-20261221-g04",
        pins=PINS, script_sha256=sha(Path(__file__).read_bytes()), parsers=report["parsers"],
        replay_helper_sha256=report["script_sha256"], shape_helper_sha256=report["shape_helper_sha256"],
        original_publication_manifest_sha256=report["publication_manifest_sha256"],
        comparisons=len(inputs)*len(remote), local_programs=len(inputs), local_by_cohort_kind=local_counts,
        benchmark_rows=len(remote), parsed=sum(b["parsed"] for b in catalog),
        unresolved=len(ambiguities), raw_token_only_comparisons=len(inputs)*len(ambiguities),
        full_code_matches=sum(r["full_code_match"] == "True" for r in leads),
        descendants=len(descendants), readiness=readiness, leads=len(reviewed),
        sources=len(sources), sources_with_leads=len(LOCAL), benchmarks_with_leads=len(by_benchmark),
        distinct_local_entries=len({r["local"] for r in reviewed}),
        distinct_local_code_hashes=len({r["local_code_sha256"] for r in reviewed}),
        distinct_source_benchmark_pairs=len({(r["source"], r["benchmark"]) for r in reviewed}),
        distinct_code_benchmark_pairs=len({(r["local_code_sha256"], r["benchmark"]) for r in reviewed}),
        cross_format_pairs=sum(r["cross_format"] == "True" for r in reviewed),
        findings=Counter(r["finding"] for r in reviewed), additional_stem_pairs=len(additions),
        inherited=Counter(r["disposition"] for r in sources.values()),
        grants_pending=sorted(s for s in sources if sources[s]["grant"] == "PENDING"),
        accepted=0, independent_groups=0, training_ready=False, formal_benchmark_allowed=False,
        split_frozen=False, new_exclusions=0,
        limitations=[
            "Replay used D01, D02 and first pilot manifests. This does not verify a new publication or later revisions.",
            "Triage combines analyst observations on repeated code and requests with computed evidence. No independent final review.",
            "Code-only bank entries have no user request. User-text hashes cover user turns only, context digests cover students or bank reference bytes.",
            "Changed paths compare CFN documents after I01 intrinsic expansion with lists treated as units. They are not edit distances.",
            "Same property expressions show local/benchmark resource IDs and exact normalized property subtrees. Reference bindings can differ.",
            "Field containment can span resources. No intrinsic evaluation, macro expansion, defaults, translation equivalence or execution.",
            "Common field overlaps cannot establish attribution. Strong sample variants remain excluded by earlier G02 decisions.",
            "Seven raw/token-only references remain unresolved. Lack of a hit does not establish independence.",
            "Preserve every source, repository, exposure, project and prior benchmark hold for all descendants.",
            "Intent YAMLs were inspected as evidence only. No upstream checker or benchmark code ran.",
        ])
    folder.mkdir(exist_ok=False)
    for name, rows in [("leads", reviewed), ("extra-stems", additions),
                       ("sources", list(sources.values())), ("descendants", list(descendants.values()))]:
        table(folder / (name + ".csv"), rows, list(rows[0]))
    save(folder / "benchmarks.json", catalog)
    save(folder / "ambiguities.json", ambiguities)
    save(folder / "result.json", result)
    save(folder / "content-manifest.json", {p.name: sha(p.read_bytes()) for p in folder.iterdir()})
    verify_manifest(folder, "content-manifest.json")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=WORK / "g04_i01")
    print(run(parser.parse_args().output))
