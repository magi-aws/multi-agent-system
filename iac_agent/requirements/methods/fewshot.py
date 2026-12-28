"""Fixed independently authored demonstrations, not retrieval from evaluation cases."""

import json

from .common import PROMPTS, extract_once

NAME = "fewshot"


def extract(context):
    return extract_once(
        context, examples=json.loads((PROMPTS / "examples-v1.json").read_text())
    )
