"""Extract, review missing/conflicting information, and ask one next question."""

from ..contract import validate_spec
from .common import extract_once

NAME = "gap_clarification"


def extract(context):
    spec = extract_once(context)
    review = context.call(
        "critic", "gaps-v1.md", {"input": context.request, "candidate": spec}
    )
    if set(review) != {"questions", "conflicts"}:
        raise ValueError("Gap review must return questions and conflicts")
    spec["questions"] = review["questions"]
    spec["conflicts"] = review["conflicts"]
    context.diagnostics["gap_review"] = review
    return validate_spec(spec)
