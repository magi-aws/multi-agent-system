"""Build a Terraform package from a validated AWS blueprint."""
import argparse
import json
from pathlib import Path

from lark.exceptions import LarkError

from .catalog import REGIONS
from . import activity
from .blueprint_contract import VERSION, grounded, refuse, require, validate_blueprint
from .blueprint_render import Plan, Question
from .blueprint_review import compare, warnings
from .budget import limited
from .cloudformation import artifacts
from .contracts import MAX_ANSWERS
from .coverage import omitted
from .costs.planning import DEFAULT_USAGE, plan_cost
from .diagram import diagram
from .hcl import render_hcl
from .providers import AgentError
from .terraform import PROVIDER_VERSION, json_text, sha256
from .terraform_cli import terraform_checks

# Must stay identical to the training prompt, see experiments/blueprint-dataset in the data repository.
PROMPT = ('Return only the magi.aws-blueprint.v1 JSON object. '
          'Policy files: {"panel.txt": "Output format setting = terraform"}')
UNAVAILABLE = "not available for this package"


def package(plan, workflow=None, progress=None):
    progress = progress or (lambda stage, _details=None: None)
    progress("DESIGN")
    document = plan.compile()
    progress("GENERATING")
    source = render_hcl(document)
    activity.candidate(document, source)
    progress("VALIDATING")
    try:
        with activity.step("Reviewer", "check", "design", resources=sum(map(len, document["resource"].values()))) as seen:
            parsed, errors = compare(plan.b, source, plan.additions, plan.deferred)
            if errors:
                seen["status"] = "failed"
    except (LarkError, ValueError, KeyError, TypeError):
        refuse("blueprint.hcl")
    if errors:
        refuse(*errors)
    digest = sha256(source)
    profile = workflow.validation if workflow else "catalog"
    region = document["provider"]["aws"]["region"]
    require(parsed["provider"]["aws"]["region"] == region, "blueprint.region")
    checks = [
        dict(id="terraform.hcl", required=True, status="PASS", evidence={"file": "main.tf"}),
        dict(id="aws.region", required=True, status="PASS", expected=region, evidence={"file": "main.tf"}),
        dict(id="blueprint.coverage", required=True, status="PASS", evidence={"file": "requirements.json"}),
    ]
    checks.extend(dict(id=f"blueprint.warning.{i}", required=False, status="WARNING",
                       evidence=dict(terraform_address=address, reason=reason))
                  for i, (address, reason) in enumerate(warnings(parsed)))
    checks.extend(terraform_checks(source, workflow.terraform if workflow else None, profile == "terraform", progress))
    failed = [c for c in checks if c["required"] and c["status"] != "PASS"]
    if failed:
        refuse(*(c["id"] for c in failed), *(d["address"] for c in failed
               for d in c.get("evidence", {}).get("diagnostics", []) if "address" in d))
    report = dict(profile=profile, provider=workflow.intake_provider if workflow else "file",
                  catalog_version=VERSION, provider_version=PROVIDER_VERSION, attempts=1,
                  candidate_sha256=digest, checks=checks)
    progress("FINALIZING")
    graph, xml = diagram(parsed, digest, blueprint=True, defaults={a["field"] for a in plan.assumptions})
    requirements = dict(profile="blueprint", catalog_version=VERSION, blueprint=plan.b,
                        assumptions=plan.assumptions, answers=plan.answers, deferred=plan.deferred)
    files = {"main.tf": source, "requirements.json": json_text(requirements),
             "design.json": json_text(dict(region=region, resources=graph["nodes"], relations=graph["edges"])),
             "graph.json": json_text(graph), "architecture.drawio": xml, "check-report.json": json_text(report)}
    if profile == "terraform":
        files[".terraform.lock.hcl"] = workflow.terraform.lock
    notes = ["# Terraform", "AWS Region · " + region, "Review requirements.json and check-report.json before use.",
             "Xem yêu cầu và kết quả kiểm tra trước khi sử dụng."]
    if plan.deferred:
        notes.append("Deferred / Chưa tạo, cần bạn quyết định — " + ", ".join(map(plan.call, plan.deferred)))
    if plan.assumptions:
        notes.append("## Chosen for you / Đã chọn giúp bạn\n\n" + "\n".join(
            f"- `{a['field']}` = `{json.dumps(a['value'], ensure_ascii=False)}` — {a['reason']}" for a in plan.assumptions))
    cost = plan_cost(parsed, DEFAULT_USAGE, digest)
    unavailable = []
    always_on = {"aws_lb", "aws_db_instance", "aws_ecs_service", "aws_nat_gateway"} & parsed["resource"].keys()
    if not always_on and any(x.startswith("aws_") for x in cost["exclusions"]):
        unavailable.append("monthly-cost")
    else:
        if workflow and workflow.cost_estimator:
            with activity.step("Draw", "tool", "AWS pricing"):
                cost = limited("tool")(workflow.cost_estimator)(cost)
        files["monthly-cost.json"] = json_text(cost)
    cloud = plan.cloud_template()
    if cloud:
        files.update(artifacts(parsed, cloud))
    else:
        unavailable.append("CloudFormation")
    notes.extend(item + " — " + UNAVAILABLE for item in unavailable)
    files["README.md"] = "\n\n".join(notes) + "\n"
    files["manifest.json"] = json_text(dict(candidate_sha256=digest, profile=profile,
        architecture_standard=graph["standard"], artifacts={
            name: dict(sha256=sha256(content), bytes=len(content.encode())) for name, content in files.items()}))
    place = f"{REGIONS[region]} ({region})" if region in REGIONS else region
    services = ", ".join(label for kind, label in (
        ("aws_vpc", "VPC"), ("aws_nat_gateway", "NAT gateway"), ("aws_lb", "Load Balancer"),
        ("aws_instance", "EC2"), ("aws_autoscaling_group", "EC2 Auto Scaling"), ("aws_db_instance", "RDS"), ("aws_s3_bucket", "S3"),
        ("aws_sqs_queue", "SQS")) if parsed["resource"].get(kind)) or "AWS"
    message = (f"Mình đã viết Terraform cho {services} ở {place}. Chưa có gì được tạo trên AWS." if plan.vi else
               f"I’ve written Terraform for {services} in {place}. No AWS resources were created.")
    if plan.deferred:
        message += ("\nChưa tạo, chờ bạn quyết định: " if plan.vi else
                    "\nNot created, waiting for your decision: ") + ", ".join(map(plan.call, plan.deferred)) + "."
    if any(db["publicly_accessible"] for db in parsed["resource"].get("aws_db_instance", {}).values()):
        message += " Cảnh báo RDS công khai." if plan.vi else " Warning! RDS is publicly accessible."
    if parsed["resource"].get("aws_ecs_task_definition"):
        message += " Phải thay image mẫu." if plan.vi else " Replace the placeholder image."
    if any(a["field"].endswith(".protocol") and "certificate" in a["reason"] for a in plan.assumptions):
        message += " Thiếu certificate nên dùng HTTP." if plan.vi else " No certificate supplied. Using HTTP."
    if graph["access"]["danger"]:
        message += (" Cảnh báo! Port mở cho mọi người: " if plan.vi else " Warning! Ports open to everyone: ") + ", ".join(graph["access"]["danger"])
    return dict(status="SUCCEEDED", report=report, files=files, assumptions=plan.assumptions,
                requirements=requirements, assistant_message=message)


def build(blueprint, answers=(), language="en", workflow=None, progress=None):
    plan = Plan(blueprint, answers, language)
    try:
        return package(plan, workflow, progress)
    except Question:
        return dict(status="WAITING_FOR_INPUT", questions=plan.pending, assumptions=plan.assumptions)


def run(workflow, request, answers, update, frozen, language, *, prepare_only=False):
    context = workflow._input_context(request, answers)
    update("REQUIREMENTS")
    if frozen:
        require(frozen.get("profile") == "blueprint" and "blueprint" in frozen, "blueprint.profile")
        blueprint = frozen["blueprint"]
    else:
        require(workflow.intake_model, "blueprint.model")
        texts = [request, *(a["value"] for a in answers)]

        def accept(b):
            grounded(validate_blueprint(b), texts)
            if missing := omitted(request, answers, b):
                raise AgentError("MODEL_OUTPUT_INVALID", "Blueprint leaves out: " + "; ".join(missing))
            return b

        blueprint = workflow._generate_intake(PROMPT, context, accept)
    if prepare_only:
        plan = Plan(blueprint, answers, language)
        try:
            document = plan.compile()
        except Question:
            return dict(status="WAITING_FOR_INPUT", questions=plan.pending)
        return dict(status="READY", requirements=dict(profile="blueprint", blueprint=blueprint),
                    spec=dict(region=document["provider"]["aws"]["region"], resources=list(document["resource"])),
                    cloudformation=bool(plan.cloud_template()))
    result = build(blueprint, answers, language, workflow, update)
    if result["status"] == "WAITING_FOR_INPUT":
        require(len(answers) < MAX_ANSWERS, "blueprint.answer_limit")
        update("REQUIREMENTS", {"requirements": dict(profile="blueprint", blueprint=blueprint,
                                                       assumptions=result["assumptions"])})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--answer", action="append", default=[], metavar="ID=VALUE")
    args = parser.parse_args()
    try:
        require(args.file.stat().st_size <= 131072, "blueprint.size")
        answers = [dict(question_id=k, value=v) for k, v in (item.split("=", 1) for item in args.answer)]
        result = build(json.loads(args.file.read_text()), answers)
        if "files" in result:
            args.out.mkdir(exist_ok=True, parents=True)
            require(not any(args.out.iterdir()), "blueprint.output_directory")
            for name, data in result.pop("files").items():
                (args.out / name).write_text(data)
        print(json_text(result))
    except (AgentError, ValueError, OSError, RecursionError) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    main()
