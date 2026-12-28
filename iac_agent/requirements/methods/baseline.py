"""Original app instruction and one call, projected without another model judge."""

import json

from ..legacy import from_interpretation
from ..runtime import baseline_context, legacy_prompt

NAME = "baseline"


def extract(context):
    values, messages = baseline_context(
        context.request["user_prompt"], context.request.get("history", [])
    )
    raw = context.roles["extractor"].complete(
        [
            {"role": "system", "content": legacy_prompt()},
            {"role": "user", "content": json.dumps(values, ensure_ascii=False)},
        ],
        trial=context.trial,
        label="baseline",
    )
    context.diagnostics["legacy_output"] = raw
    return from_interpretation(raw, messages)
