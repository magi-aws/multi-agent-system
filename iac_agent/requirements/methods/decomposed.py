"""Extractor, independent critic, then synthesizer using the original user input."""

from ..contract import validate_spec
from .common import extract_once

NAME = "decomposed"


def extract(context):
    candidate = extract_once(context)
    review = context.call(
        "critic", "critic-v1.md", {"input": context.request, "candidate": candidate}
    )
    context.diagnostics["critic"] = review
    return validate_spec(
        context.call(
            "synthesizer",
            "synthesize-v1.md",
            {"input": context.request, "candidate": candidate, "review": review},
        )
    )
