"""Configurable extraction strategies; each strategy has the same request contract."""

from . import (
    baseline,
    consistency,
    decomposed,
    fewshot,
    fewshot_format,
    format_instruction,
    gaps,
    reflection,
    structured,
)

METHODS = {
    module.NAME: module.extract
    for module in (
        baseline,
        structured,
        gaps,
        decomposed,
        fewshot,
        consistency,
        reflection,
        format_instruction,
        fewshot_format,
    )
}
