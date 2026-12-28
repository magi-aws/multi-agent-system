"""A verifier returns corrected requirements and an explicit unsupported-fact list."""

from ..contract import validate_spec
from .common import extract_once

NAME = "reflection"


def extract(context):
    candidate = extract_once(context)
    review = context.call(
        "critic", "verify-v1.md", {"input": context.request, "candidate": candidate}
    )
    if set(review) != {"spec", "unsupported_fields", "issues"}:
        raise ValueError(
            "Verification must include spec, unsupported_fields and issues"
        )
    context.diagnostics["verification"] = {
        key: review[key] for key in ("unsupported_fields", "issues")
    }
    return validate_spec(review["spec"])
