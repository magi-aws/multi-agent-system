"""Build immutable blueprint labels first; let a teacher verbalize visible facts."""

import re
from copy import deepcopy

from blueprint_data import (
    TYPE_PAIRS,
    digest,
    empty_blueprint,
    read_hcl,
    source_blueprint,
    validate_blueprint,
)

REGIONS = ("ap-southeast-1", "eu-central-1", "us-east-1")
SCENARIOS = (
    "complete_request",
    "missing_detail",
    "contradiction",
    "correction",
    "short_followup",
    "code_edit",
    "assistant_proposal",
)


def escaped(token):
    return str(token).replace("~", "~0").replace("/", "~1")


def leaf_strings(value):
    if isinstance(value, str):
        yield value
    elif type(value) is bool:
        yield "true" if value else "false"
    elif type(value) in {int, float}:
        yield str(value)
    elif isinstance(value, dict):
        if set(value) == {"parameter"}:
            yield "var." + value["parameter"]
            yield value["parameter"]
        for item in value.values():
            yield from leaf_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from leaf_strings(item)


def file_quote(code, value):
    for token in sorted(set(leaf_strings(value)), key=len, reverse=True):
        if len(token) >= 3 and token in code:
            for line in code.splitlines():
                if token in line:
                    return line.strip()
    # Full-source citation is explicit when no narrow lexical anchor exists.
    # Such records still need independent source parsing and a context-size audit.
    return code


def assignment(seed, language, scenario):
    if scenario not in SCENARIOS:
        raise ValueError("Unknown supervised scenario")
    resources = seed["source_graph"]["resources"]
    if scenario != "code_edit" and any(
        "provider" in row["properties"] for row in resources
    ):
        raise ValueError(
            "Aliased-provider fragments need a project-aware non-code label"
        )
    blueprint = source_blueprint(seed["source_graph"], seed["source_format"])
    region_index = int(digest(seed["id"])[:8], 16) % len(REGIONS)
    region, previous_region = (
        REGIONS[region_index],
        REGIONS[(region_index + 1) % len(REGIONS)],
    )
    if seed.get("source_region"):
        region = seed["source_region"]
        previous_region = next(
            candidate for candidate in REGIONS if candidate != region
        )
    literal_regions = set()
    if seed["source_format"] == "terraform":
        providers = read_hcl("\n".join(seed["files"].values())).get("provider", [])
        literal_regions = {
            body["region"]
            for block in providers
            for name, body in block.items()
            if name == "aws"
            and isinstance(body.get("region"), str)
            and re.fullmatch(r"[a-z]{2}(?:-gov)?-[a-z]+-\d", body["region"])
        }
        if len(literal_regions) > 1:
            raise ValueError(
                "Multi-region source needs a multi-region blueprint profile"
            )
        if literal_regions:
            region = next(iter(literal_regions))
            previous_region = next(
                candidate for candidate in REGIONS if candidate != region
            )
    source_region_constraints = literal_regions | (
        {seed["source_region"]} if seed.get("source_region") else set()
    )
    zone_regions = {
        value[:-1]
        for value in leaf_strings(resources)
        if re.fullmatch(r"[a-z]{2}(?:-gov)?-[a-z]+-\d[a-z]", value)
    }
    if len(source_region_constraints | zone_regions) > 1:
        raise ValueError(
            "Source provider and availability zones require incompatible regions"
        )
    if zone_regions:
        region = next(iter(zone_regions))
        previous_region = next(
            candidate for candidate in REGIONS if candidate != region
        )
    blueprint["region"] = region
    source_code = "\n".join(seed["files"].values())
    allowed_parameters = sorted(
        set(seed["source_graph"].get("parameters", []))
        | set(re.findall(r"\bvar\.([A-Za-z_][A-Za-z_0-9]*)", source_code))
    )
    blueprint["constraints"] = {
        "artifact_scope": seed["artifact_scope"],
        "require_fixed_region": True,
        "parameter_policy": {
            "allowed_names": allowed_parameters,
            "allow_new_parameters": False,
        },
    }
    files, roles, expected_sources = {}, ["user"], {}
    omitted_path = None
    constraints = [
        "The user explicitly requires a fixed deployment region rather than an invented/default/unspecified region, and only permits the listed named source parameters. Do not grant permission to parameterize the missing region or add arbitrary new parameters."
    ]
    if scenario == "missing_detail":
        # A literal availability zone can reveal its region; withhold the output
        # format instead for those sources and for a deterministic other subset.
        omit_format = region_index == 1 or bool(
            re.search(r"\b[a-z]{2}(?:-gov)?-[a-z]+-\d[a-z]\b", str(resources))
        )
        omitted_path = "/output_format" if omit_format else "/region"
        blueprint["output_format" if omit_format else "region"] = (
            "unspecified" if omit_format else None
        )
        blueprint["questions"] = [
            {
                "path": omitted_path,
                "question": (
                    "Bạn muốn dùng Terraform hay CloudFormation?"
                    if language == "vi"
                    else "Should the output use Terraform or CloudFormation?"
                )
                if omit_format
                else (
                    "Bạn muốn dùng vùng AWS nào?"
                    if language == "vi"
                    else "Which AWS region should be used?"
                ),
                "blocking": True,
            }
        ]
        blueprint["ready"] = False
        constraints.append(
            "The user has not selected an IaC format. Do not mention Terraform, CloudFormation, CFN or the source language in user messages; ask for generic infrastructure code."
            if omit_format
            else "Do not mention any region, city, provider alias, or hidden omitted answer in the user request."
        )
    elif scenario == "contradiction":
        blueprint["region"] = None
        blueprint["constraints"]["single_region"] = True
        blueprint["questions"] = [
            {
                "path": "/region",
                "question": "Chỉ chọn một vùng: bạn xác nhận vùng nào?"
                if language == "vi"
                else "Only one region is allowed: which region do you confirm?",
                "blocking": True,
            }
        ]
        blueprint["conflicts"] = [
            {"path": "/region", "values": [previous_region, region], "evidence": []}
        ]
        blueprint["ready"] = False
        constraints.append(
            "State two incompatible single-region requirements in the same user message; do not correct, supersede, approve both regions, or describe two environments."
        )
    elif scenario == "correction":
        roles = ["user", "assistant", "user"]
        expected_sources["/region"] = "turn:2"
        constraints.append(
            f"User turn 0 chooses {previous_region}. User turn 2 explicitly replaces only the region with {region}. Preserve all other decisions."
        )
    elif scenario == "short_followup":
        roles = ["user", "assistant", "user"]
        expected_sources["/region"] = "turn:2"
        constraints.append(
            f"User turn 0 gives all facts except region. Assistant asks only for region. Final user answer is exactly {region}, with no extra prose."
        )
    elif scenario == "assistant_proposal":
        blueprint = empty_blueprint()
        blueprint["questions"] = [
            {
                "path": "/resources",
                "question": "Bạn muốn triển khai workload nào và đã chọn phương án nào?"
                if language == "vi"
                else "What workload do you want, and which design have you chosen?",
                "blocking": True,
            }
        ]
        blueprint["proposals"] = [
            {
                "path": "/resources",
                "value": [{"type": row["type"]} for row in resources],
                "reason": "Assistant suggestion not approved by the user",
            }
        ]
        roles = ["user", "assistant", "user"]
        constraints = [
            "User asks a generic question about using AWS for a project, without specifying a workload, service, architecture, region, or output format. Assistant suggests only the resource types in assistant_proposal_types as an unapproved illustration. Final user asks for explanation and explicitly has not chosen or authorized the proposal. Do not place proposed technical decisions in user messages."
        ]
    elif scenario == "code_edit":
        files = deepcopy(seed["files"])
        blueprint["intent"] = "modify"
        blueprint["observed_resources"] = deepcopy(resources)
        for row in blueprint["observed_resources"]:
            row["operation"] = "reference"
        for row in blueprint["resources"]:
            row["operation"] = "update"
        blueprint["constraints"]["baseline_adopted"] = True
        candidates = [
            (index, key, value)
            for index, row in enumerate(resources)
            for key, value in row["properties"].items()
            if (type(value) is bool and key == "versioning")
            or (type(value) is int and key == "count")
            or (
                isinstance(value, str)
                and key in {"name", "instance_type", "description"}
            )
        ]
        if not candidates:
            raise ValueError("No unambiguous scalar property for the code-edit pilot")
        priority = {
            "description": 0,
            "instance_type": 1,
            "name": 2,
            "count": 3,
            "versioning": 4,
        }
        candidates.sort(
            key=lambda candidate: (priority.get(candidate[1], 99), candidate[0])
        )
        index, key, old = candidates[0]
        if type(old) is bool:
            new = not old
        elif type(old) is int:
            new = old + 1
        elif key == "instance_type":
            prefix = (
                "db."
                if old.startswith("db.")
                else "cache."
                if old.startswith("cache.")
                else ""
            )
            new = prefix + ("t3.small" if old != prefix + "t3.small" else "t3.micro")
        elif key == "name":
            new = "magi-edited-" + digest(seed["id"])[:8]
        else:
            new = "Updated configuration description"
        blueprint["resources"][index]["properties"][key] = new
        changed_path = f"/resources/{index}/properties/" + escaped(key)
        constraints.append(
            f"User adopts the attached configuration as the desired baseline, explicitly preserves unrelated settings and changes only property {key} of resource {resources[index]['id']} from {old!r} to {new!r}. The deployment region is {region}. Do not say the infrastructure is already deployed. Do not expose JSON pointers in the user message."
        )
        filename, code = next(iter(files.items()))
        for collection in ("resources", "observed_resources"):
            for position, row in enumerate(blueprint[collection]):
                native_type = TYPE_PAIRS[row["type"]][
                    0 if seed["source_format"] == "terraform" else 1
                ]
                blueprint["evidence"].append(
                    {
                        "path": f"/{collection}/{position}/type",
                        "source": "file:" + filename,
                        "quote": file_quote(code, native_type),
                    }
                )
                for name, value in row["properties"].items():
                    path = f"/{collection}/{position}/properties/" + escaped(name)
                    if path != changed_path:
                        blueprint["evidence"].append(
                            {
                                "path": path,
                                "source": "file:" + filename,
                                "quote": file_quote(code, value),
                            }
                        )
    facts = []

    def add(path, value, description=None, source="turn:0", conflict_index=None):
        facts.append(
            {
                "id": f"f{len(facts)}",
                "path": path,
                "value": value,
                "description": description or path,
                "required_source": expected_sources.get(path, source),
                "conflict_index": conflict_index,
            }
        )

    add("/cloud", "aws", "The user is discussing AWS")
    if blueprint["output_format"] != "unspecified":
        add("/output_format", blueprint["output_format"], "Requested IaC output format")
    if blueprint["region"] is not None:
        add("/region", blueprint["region"], "Requested deployment region")
    for name, value in blueprint["constraints"].items():
        add("/constraints/" + escaped(name), value)
    if scenario != "code_edit":
        for position, row in enumerate(blueprint["resources"]):
            add(
                f"/resources/{position}/type",
                row["type"],
                f"Required resource {row['id']}",
            )
            for name, value in row["properties"].items():
                add(
                    f"/resources/{position}/properties/" + escaped(name),
                    value,
                    f"Property {name} of {row['id']}",
                )
    else:
        add(changed_path, new, "The one user-requested property change")
    if scenario == "contradiction":
        add("/region", previous_region, "First incompatible region", conflict_index=0)
        add("/region", region, "Second incompatible region", conflict_index=1)
    return {
        "blueprint": blueprint,
        "input_files": files,
        "facts": facts,
        "expected_roles": roles,
        "language": language,
        "scenario": scenario,
        "omitted_path": omitted_path,
        "composition_constraints": constraints,
        "assistant_proposal_types": [row["type"] for row in resources]
        if scenario == "assistant_proposal"
        else [],
        "forbidden_metadata": [
            "fact IDs",
            "JSON pointers",
            "blueprint schema",
            "ready flag",
            "null region",
            "annotation task",
        ],
    }


def finish_assignment(planned, response):
    if not isinstance(response, dict) or set(response) != {"conversation", "quotes"}:
        raise ValueError("Composer returns only conversation and fact quotes")
    conversation = response["conversation"]
    if not isinstance(conversation, list) or any(
        not isinstance(row, dict) for row in conversation
    ):
        raise ValueError("Composer conversation must be a list of message objects")
    if [row.get("role") for row in conversation] != planned["expected_roles"]:
        raise ValueError(
            "Composer conversation roles do not match the planned scenario"
        )
    if any(
        set(row) != {"role", "content"} or not isinstance(row["content"], str)
        for row in conversation
    ):
        raise ValueError("Invalid composed conversation")
    quotes = response["quotes"]
    if not isinstance(quotes, dict):
        raise TypeError("Composer quotes must be keyed by supplied fact ID")
    if set(quotes) != {row["id"] for row in planned["facts"]}:
        raise ValueError("Composer must quote every supplied fact exactly once")
    blueprint = deepcopy(planned["blueprint"])
    for fact in planned["facts"]:
        quote = quotes[fact["id"]]
        if (
            not isinstance(quote, dict)
            or set(quote) != {"source", "quote"}
            or quote["source"] != fact["required_source"]
        ):
            raise ValueError("Composer fact evidence has the wrong source")
        evidence = {"path": fact["path"], **quote}
        if fact["conflict_index"] is None:
            blueprint["evidence"].append(evidence)
        else:
            blueprint["conflicts"][0]["evidence"].append(evidence)
    if planned.get("omitted_path") == "/region" and any(
        re.search(r"\b[a-z]{2}(?:-gov)?-[a-z]+-\d\b", row["content"])
        for row in conversation
        if row["role"] == "user"
    ):
        raise ValueError("Omitted region leaked into the model-visible request")
    if planned.get("omitted_path") == "/output_format" and any(
        re.search(r"(?i)\b(?:terraform|cloudformation|cfn)\b", row["content"])
        for row in conversation
        if row["role"] == "user"
    ):
        raise ValueError("Omitted output format leaked into the model-visible request")
    if (
        planned["scenario"] == "short_followup"
        and conversation[-1]["content"].strip() != blueprint["region"]
    ):
        raise ValueError("Short follow-up must contain only the requested region")
    validate_blueprint(blueprint, conversation, planned["input_files"])
    return {
        "conversation": conversation,
        "input_files": deepcopy(planned["input_files"]),
        "blueprint": blueprint,
        "annotation_notes": "Blueprint target constructed before language composition; model wrote conversation and fact quotations only. Semantic review still required.",
    }
