"""Three independent sampled extractions; merge majority facts and expose disagreement."""

import json
from collections import Counter
from copy import deepcopy

from ..contract import FIELDS, empty_spec, validate_spec
from .common import extract_once

NAME = "self_consistency"


def _facts(spec):
    result = {"services." + name: True for name in spec["services"]}
    if spec["region"] is not None:
        result["region"] = spec["region"]
    for section in FIELDS:
        result.update(
            {section + "." + key: value for key, value in spec[section].items()}
        )
    return result


def extract(context):
    candidates = []
    failures = []
    for index in range(3):
        try:
            candidates.append(extract_once(context, temperature=0.7))
        except (ValueError, RuntimeError) as error:
            failures.append({"sample": index, "error": str(error)})
    context.diagnostics["failed_samples"] = failures
    if len(candidates) < 2:
        raise ValueError("Fewer than two valid self-consistency samples")
    fields = [_facts(spec) for spec in candidates]
    output = empty_spec()
    disagreements = []
    for field in sorted(set().union(*(set(row) for row in fields))):
        votes = Counter(
            json.dumps(row.get(field), sort_keys=True, ensure_ascii=False)
            for row in fields
        )
        winner, count = votes.most_common(1)[0]
        if len(votes) > 1:
            disagreements.append({"field": field, "votes": dict(votes)})
        value = json.loads(winner)
        if count < 2 or value is None:
            continue
        if field.startswith("services."):
            output["services"].append(field.split(".", 1)[1])
        elif field == "region":
            output["region"] = value
        else:
            section, key = field.split(".", 1)
            output[section][key] = value
        for candidate, values in zip(candidates, fields):
            if values.get(field) == value and field in candidate["evidence"]:
                output["evidence"][field] = candidate["evidence"][field]
                break
    for key in ("assumptions", "conflicts", "questions"):
        votes = Counter(
            json.dumps(row[key], sort_keys=True, ensure_ascii=False)
            for row in candidates
        )
        winner, count = votes.most_common(1)[0]
        output[key] = json.loads(winner) if count >= 2 else deepcopy(candidates[0][key])
    context.diagnostics["sample_disagreements"] = disagreements
    return validate_spec(output)
