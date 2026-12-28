"""Shared method input, role dispatch and versioned prompt loading."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..contract import SPEC_SCHEMA, validate_spec

PROMPTS = Path(__file__).parents[1] / "prompts"


@dataclass
class Context:
    request: dict
    roles: dict
    trial: str
    method: str
    diagnostics: dict = field(default_factory=dict)
    calls: int = 0

    def call(
        self,
        role: str,
        template: str,
        data: dict | None = None,
        demonstrations: list[dict] | None = None,
        instruction_suffix: str | None = None,
        **options,
    ) -> dict:
        prompt = (
            (PROMPTS / template)
            .read_text()
            .replace("{{SCHEMA}}", json.dumps(SPEC_SCHEMA, ensure_ascii=False))
        )
        if instruction_suffix:
            prompt += "\n" + instruction_suffix
        messages = [{"role": "system", "content": prompt}]
        for example in demonstrations or []:
            messages.extend(
                [
                    {
                        "role": "user",
                        "content": json.dumps(example["input"], ensure_ascii=False),
                    },
                    {
                        "role": "assistant",
                        "content": json.dumps(example["output"], ensure_ascii=False),
                    },
                ]
            )
        messages.append(
            {
                "role": "user",
                "content": json.dumps(data or self.request, ensure_ascii=False),
            }
        )
        self.calls += 1
        return self.roles[role].complete(
            messages,
            trial=self.trial,
            label=f"{self.method}/{role}/{self.calls}",
            **options,
        )


def extract_once(context: Context, *, examples=None, **options) -> dict[str, Any]:
    return validate_spec(
        context.call(
            "extractor", "structured-v1.md", demonstrations=examples, **options
        )
    )
