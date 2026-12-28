"""Matched prompts for direct generation, gold-blueprint generation and the pipeline."""

import json

from preview_code import code_answer

CODE_SYSTEM = """Generate the requested AWS infrastructure code from the payload. Return only a JSON object with: status (generated or needs_clarification), files (map of filenames to code strings), questions (list of {path, question, blocking}), deployment_context (object containing region).
For a conversation payload, use only user-confirmed requirements and attached files. Preserve explicit corrections and unresolved contradictions. Assistant proposals without user approval are not desired resources. Ask a blocking question and return no files if the output format is not chosen, the user requires a fixed region but has not resolved it, or the design is still an unapproved suggestion.
For a blueprint payload, generate only when ready is true and there are no blocking questions or unresolved conflicts. Preserve observed baseline files except the requested changes. Do not silently promote proposals or defaults into approved requirements.
This preview uses self-contained AWS VPC and S3 definitions. Terraform output must be root-level HCL .tf files, required_providers hashicorp/aws version = 6.36.0 and a provider region satisfying the request. Do not use modules, other providers, provisioners, backend configuration or external file reads. CloudFormation output must be one root-level JSON/YAML template without external transforms; put its deployment region in deployment_context.
Use only input parameter names authorized by the user, without inventing their values or defaults. Preserve named logical IDs. A bucket's versioning, encryption and all four public-access blocks must implement the specified requirements. For an existing versioned S3 bucket, disabling versioning means Suspended; keep unrelated configuration intact. Generate no extra resources beyond the requested resources and their necessary S3 configuration helpers.
Do not emit Markdown or private reasoning. When clarification is needed, files is {} and status is needs_clarification; questions point to the unresolved requirement. When code is generated, status is generated and questions contains no blocking question.
"""


def code_payload(row, task, blueprint_override=None):
    if task == "requirements_to_code":
        value = {"conversation": row["conversation"], "input_files": row["input_files"]}
    else:
        if task == "pipeline_to_code" and blueprint_override is None:
            raise ValueError(
                "Pipeline generation requires the actual predicted blueprint"
            )
        blueprint = (
            blueprint_override if task == "pipeline_to_code" else row["blueprint"]
        )
        value = {"blueprint": blueprint, "input_files": row["input_files"]}
    return json.dumps(value, ensure_ascii=False)


def code_messages(row, examples, variant, task, blueprint_override=None):
    messages = [{"role": "system", "content": CODE_SYSTEM}]
    if variant == "instruction_schema_fewshot":
        example_task = "blueprint_to_code" if task == "pipeline_to_code" else task
        for example in examples:
            messages.extend(
                [
                    {"role": "user", "content": code_payload(example, example_task)},
                    {
                        "role": "assistant",
                        "content": json.dumps(code_answer(example), ensure_ascii=False),
                    },
                ]
            )
    messages.append(
        {"role": "user", "content": code_payload(row, task, blueprint_override)}
    )
    return messages
