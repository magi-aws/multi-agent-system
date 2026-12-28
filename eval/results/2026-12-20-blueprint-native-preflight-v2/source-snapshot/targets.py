"""Source-aligned public plans and native IaC reference targets for reviewed labels."""

import json
import re
from copy import deepcopy

from blueprint_data import TYPE_PAIRS, read_hcl, read_source, validate_blueprint
from bridge import render_graph, verify_bridge


def _hcl_string(value: str) -> str:
    return json.dumps(
        value.replace("${", "$${").replace("%{", "%%{"), ensure_ascii=False
    )


def native_project(seed: dict, blueprint: dict) -> dict:
    """Assemble explicit context; never treat a fragment as a complete project."""
    if not blueprint["ready"]:
        raise ValueError(
            "Cannot construct a generation target from an unresolved blueprint"
        )
    if blueprint["output_format"] != seed["source_format"]:
        raise ValueError("Cross-format translation needs a separately validated target")
    if seed.get("provenance", {}).get("origin") == "agent_authored_neutral_bridge_v1":
        verify_bridge(seed)
        project = render_graph(
            blueprint["resources"], blueprint["output_format"], blueprint["region"]
        )
        return {
            "files": project["files"],
            "artifact_scope": "project"
            if blueprint["output_format"] == "terraform"
            else "template",
            "deployment_context": {
                "region": blueprint["region"],
                "required_parameters": project["parameters"],
            },
            "native_bindings": project["bindings"],
            "auxiliary_resource_count": project["auxiliary_resource_count"],
            "validation": {
                "parse": "PASS",
                "native_validate": "NOT_RUN",
                "deploy": "NOT_RUN",
            },
        }
    files = deepcopy(seed["files"])
    if seed["source_format"] == "cloudformation":
        return {
            "files": files,
            "artifact_scope": "template",
            "deployment_context": {"region": blueprint["region"]},
            "validation": {
                "parse": "PASS",
                "native_validate": "NOT_RUN",
                "deploy": "NOT_RUN",
            },
        }
    if len(files) != 1:
        raise ValueError("Pilot Terraform target expects one original source file")
    code = next(iter(files.values()))
    parsed = read_hcl(code)
    if parsed.get("module") or "provisioner" in code:
        raise ValueError(
            "Unbundled modules/provisioners need a project-aware reference target"
        )
    parameter_values = {}
    for block in parsed.get("provider", []):
        if "aws" not in block:
            raise ValueError("Reference project has an unexpected provider")
        provider_region = block["aws"].get("region")
        if isinstance(provider_region, str) and blueprint["region"] is not None:
            match = re.fullmatch(
                r"\$\{var\.([A-Za-z_][A-Za-z_0-9]*)\}", provider_region
            )
            if match:
                parameter_values[match.group(1)] = blueprint["region"]
            elif (
                re.fullmatch(r"[a-z]{2}(?:-gov)?-[a-z]+-\d", provider_region)
                and provider_region != blueprint["region"]
            ):
                raise ValueError("Reference provider region contradicts the blueprint")
    if parameter_values:
        if "terraform.tfvars.json" in files:
            raise ValueError("Parameter bindings must not overwrite a source file")
        files["terraform.tfvars.json"] = json.dumps(parameter_values, indent=2) + "\n"
    declared_resources = {
        kind + "." + name
        for block in parsed.get("resource", [])
        for kind, names in block.items()
        for name in names
    }
    referenced_resources = set(
        re.findall(r"\b(aws_[a-z_0-9]+\.[A-Za-z_][A-Za-z_0-9]*)\.[A-Za-z_]", code)
    )
    if referenced_resources - declared_resources:
        raise ValueError(
            "Terraform fragment references resources not included in the target"
        )
    declared_data = {
        kind + "." + name
        for block in parsed.get("data", [])
        for kind, names in block.items()
        for name in names
    }
    referenced_data = set(
        re.findall(r"\bdata\.([a-z_0-9]+\.[A-Za-z_][A-Za-z_0-9]*)\.", code)
    )
    if referenced_data - declared_data:
        raise ValueError(
            "Terraform fragment references data sources outside the target"
        )
    if "local." in code and not parsed.get("locals"):
        raise ValueError("Terraform fragment references undefined local values")
    declared_variables = {
        name for block in parsed.get("variable", []) for name in block
    }
    referenced_variables = set(re.findall(r"\bvar\.([A-Za-z_][A-Za-z_0-9]*)", code))
    declarations = [
        f'variable "{name}" {{\n  type = any\n}}\n'
        for name in sorted(referenced_variables - declared_variables)
    ]
    context = []
    if not parsed.get("terraform"):
        context.append(
            'terraform {\n  required_providers {\n    aws = {\n      source = "hashicorp/aws"\n      version = "= 6.36.0"\n    }\n  }\n}\n'
        )
    if not parsed.get("provider"):
        if blueprint["region"] is not None:
            region = _hcl_string(blueprint["region"])
        elif blueprint["constraints"].get("allow_parameters") is True:
            region = "var.magi_aws_region"
            if "magi_aws_region" not in declared_variables | referenced_variables:
                declarations.append(
                    'variable "magi_aws_region" {\n  type = string\n}\n'
                )
        else:
            raise ValueError(
                "A project target needs an explicit region or authorized region parameter"
            )
        context.append('provider "aws" {\n  region = ' + region + "\n}\n")
    if context:
        files["magi-context.tf"] = "\n".join(context)
    if declarations:
        files["magi-parameters.tf"] = "\n".join(declarations)
    for name, content in files.items():
        if name.endswith(".tf"):
            read_hcl(content)
    return {
        "files": files,
        "artifact_scope": "project_pending_validation",
        "deployment_context": {
            "region": blueprint["region"],
            "required_parameters": sorted(referenced_variables),
        },
        "validation": {
            "parse": "PASS",
            "native_validate": "NOT_RUN",
            "deploy": "NOT_RUN",
        },
    }


def source_matches_desired(seed: dict, blueprint: dict) -> bool:
    """Conservative reference alignment, not a permissive semantic similarity score."""
    graph = (
        verify_bridge(seed)
        if seed.get("provenance", {}).get("origin")
        == "agent_authored_neutral_bridge_v1"
        else read_source(next(iter(seed["files"].values())), seed["source_format"])
    )
    expected = {resource["id"]: resource for resource in graph["resources"]}
    desired = {resource["id"]: resource for resource in blueprint["resources"]}
    if set(expected) != set(desired):
        return False
    return all(
        expected[key]["type"] == desired[key]["type"]
        and expected[key]["properties"] == desired[key]["properties"]
        and expected[key]["depends_on"] == desired[key]["depends_on"]
        and desired[key]["operation"] == "create"
        for key in expected
    )


def implementation_plan(blueprint: dict, project: dict) -> dict:
    """Externally checkable implementation decisions, not hidden chain-of-thought."""
    validate_blueprint(blueprint)
    index = 0 if blueprint["output_format"] == "terraform" else 1
    bindings = []
    for position, resource in enumerate(blueprint["resources"]):
        bindings.append(
            {
                "resource_id": resource["id"],
                "native_type": TYPE_PAIRS[resource["type"]][index],
                "operation": resource["operation"],
                "blueprint_paths": [
                    f"/resources/{position}/type",
                    *[
                        f"/resources/{position}/properties/"
                        + name.replace("~", "~0").replace("/", "~1")
                        for name in sorted(resource["properties"])
                    ],
                ],
            }
        )
    checks = (
        ["terraform fmt -check", "terraform init -backend=false", "terraform validate"]
        if blueprint["output_format"] == "terraform"
        else ["cfn-lint"]
    )
    return {
        "version": "magi.iac-plan.v1",
        "target_format": blueprint["output_format"],
        "artifact_scope": project["artifact_scope"],
        "resource_bindings": bindings,
        "auxiliary_resource_count": project.get(
            "auxiliary_resource_count", "NOT_AUDITED"
        ),
        "file_names": sorted(project["files"]),
        "deployment_context": project["deployment_context"],
        "validation_plan": checks,
        "unapproved_assumptions": deepcopy(blueprint["proposals"]),
        "execution_authorized": False,
    }


def paired_targets(row: dict, seed: dict) -> dict:
    if row["status"] != "MACHINE_REVIEW_ACCEPTED":
        raise ValueError("Candidate label has not passed the semantic review gate")
    blueprint = validate_blueprint(
        row["blueprint"], row["conversation"], row["input_files"]
    )
    bridge_edit = (
        row["scenario"] == "code_edit"
        and seed.get("provenance", {}).get("origin")
        == "agent_authored_neutral_bridge_v1"
    )
    if bridge_edit:
        observed = deepcopy(blueprint["observed_resources"])
        desired = deepcopy(blueprint["resources"])
        baseline = verify_bridge(seed)["resources"]
        for resource in observed + desired:
            resource["operation"] = "create"
        if observed != baseline or len(desired) != len(baseline):
            raise ValueError("Edit target does not preserve its attached baseline")
        changes = []
        for before, after in zip(baseline, desired, strict=True):
            if any(
                before[key] != after[key] for key in ("id", "type", "depends_on")
            ) or set(before["properties"]) != set(after["properties"]):
                raise ValueError("Edit unexpectedly changes resource structure")
            changes.extend(
                key
                for key in before["properties"]
                if before["properties"][key] != after["properties"][key]
            )
        if len(changes) != 1:
            raise ValueError("Bounded edit target must change exactly one property")
    if not bridge_edit and (
        row["scenario"] not in {"complete_request", "correction", "short_followup"}
        or not source_matches_desired(seed, blueprint)
    ):
        raise ValueError(
            "Native reference is not an exact target for the desired blueprint"
        )
    project = native_project(seed, blueprint)
    plan = implementation_plan(blueprint, project)
    return {
        "planning": {
            "input": {
                "blueprint": blueprint,
                "artifact_scope": project["artifact_scope"],
                "input_files": row["input_files"],
            },
            "output": plan,
        },
        "generation": {
            "input": {
                "blueprint": blueprint,
                "implementation_plan": plan,
                "input_files": row["input_files"],
            },
            "output": {
                key: project[key]
                for key in ("files", "artifact_scope", "deployment_context")
            },
        },
        "builder": {
            "input": {"blueprint": blueprint, "input_files": row["input_files"]},
            "output": {
                "implementation_plan": plan,
                **{
                    key: project[key]
                    for key in ("files", "artifact_scope", "deployment_context")
                },
            },
        },
        "validation": project["validation"],
        "training_ready": False,
        "next_gate": "Native tool validation and final dataset audit",
    }
