"""JSON-mode extraction with a required schema and independent shape validation."""

from .common import extract_once

NAME = "structured"


def extract(context):
    return extract_once(context)
