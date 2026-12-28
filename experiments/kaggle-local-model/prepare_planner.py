"""Prepare a private, synthetic Planner-only Kaggle experiment. No repository archive."""
import argparse
import inspect
from iac_agent.llm.choices import allowed_tokens, compact_reference
from copy import deepcopy
import json
from pathlib import Path

from iac_agent.catalog import fixture_intake, parse_intake, ready
from iac_agent.knowledge import KnowledgeService
from iac_agent.terraform import design_for
from iac_agent.workflow import PLAN_TOOL_PROMPT, RunContext, Workflow

REQUESTS = {
    "s3": "Create a private S3 bucket with versioning in Tokyo.",
    "vpc": "Tạo VPC 10.20.0.0/16 ở Frankfurt, subnet private 10.20.1.0/24 và 10.20.2.0/24, không EC2, không S3.",
    "ec2-s3": ("Tạo VPC 10.42.0.0/16 ở Singapore, subnet private 10.42.1.0/24 và EC2 t3.micro "
               "không public IP, không inbound hoặc NAT. Thêm S3 private, bật versioning."),
}


class Capture:
    name = "capture"

    def generate(self, prompt, context):
        if prompt != PLAN_TOOL_PROMPT:
            raise ValueError("Unexpected Planner prompt")
        self.context = deepcopy(context)
        return {"action": "final", "design": context["allowed_design"]}


def cases():
    result = {}
    for name, request in REQUESTS.items():
        spec, questions, _ = ready(*parse_intake(fixture_intake(request, [])))
        if questions or not spec:
            raise ValueError(name)
        capture = Capture()
        docs = KnowledgeService({"aws-knowledge": None})
        workflow = Workflow(model=capture, knowledge=docs, llm_call_mode="full")
        workflow._plan({"context": RunContext({"spec": spec}, lambda *_: None)})
        if capture.context["allowed_design"] != design_for(spec):
            raise ValueError("Unexpected design")
        result[name] = capture.context
    return result


def build(folder, owner, slug, *, cpu=False):
    folder.mkdir(parents=True, exist_ok=False)
    worker = Path(__file__).with_name("planner_probe.py").read_text()
    payload = "PROMPT = " + repr(PLAN_TOOL_PROMPT) + "\nCASES = " + repr(cases()) + "\n" + worker
    helpers = inspect.getsource(allowed_tokens) + "\n" + inspect.getsource(compact_reference)
    payload = f"CPU = {cpu!r}\n" + helpers + "\n" + payload
    compile(payload, "probe.py", "exec")
    (folder / "probe.py").write_text(payload)
    metadata = {"id": f"{owner}/{slug}", "title": slug.replace("-", " "), "code_file": "probe.py",
                "language": "python", "kernel_type": "script", "is_private": True,
                "enable_gpu": not cpu, "enable_internet": True,
                "dataset_sources": [], "competition_sources": [], "kernel_sources": [], "model_sources": []}
    if not cpu:
        metadata["machine_shape"] = "NvidiaTeslaT4"
    (folder / "kernel-metadata.json").write_text(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--cpu", action="store_true")
    args = parser.parse_args()
    build(args.output, args.owner, args.slug, cpu=args.cpu)
