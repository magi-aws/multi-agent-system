"""Fixed general demonstrations plus an independently authored format example."""

import json

from .common import PROMPTS, extract_once

NAME = "fewshot_format"


def extract(context):
    examples = json.loads((PROMPTS / "examples-v1.json").read_text())
    examples += json.loads((PROMPTS / "examples-format-v1.json").read_text())
    return extract_once(
        context,
        examples=examples,
        instruction_suffix=(PROMPTS / "field-mapping-v1.md").read_text(),
    )
