"""Explicit ontology field mapping, without extra demonstrations."""

from .common import PROMPTS, extract_once

NAME = "format_instruction"


def extract(context):
    return extract_once(
        context, instruction_suffix=(PROMPTS / "field-mapping-v1.md").read_text()
    )
