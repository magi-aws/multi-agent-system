"""Transparent development-preview metrics; no model selection or gold repair."""

import json

from blueprint_data import pointer_get, validate_blueprint


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def facts(blueprint):
    if not isinstance(blueprint, dict):
        return set()
    result = set()

    def add(path, value):
        result.add((path, encoded(value)))

    def walk(path, value):
        if isinstance(value, dict) and value:
            for key, child in value.items():
                walk(path + "/" + str(key), child)
        else:
            add(path, value)

    for name in ("intent", "cloud", "output_format", "region"):
        if blueprint.get(name) not in (None, "unspecified"):
            add(name, blueprint[name])
    if isinstance(blueprint.get("constraints"), dict):
        walk("constraints", blueprint["constraints"])
    for collection in ("resources", "observed_resources"):
        for resource in (
            blueprint.get(collection, [])
            if isinstance(blueprint.get(collection), list)
            else []
        ):
            if not isinstance(resource, dict):
                continue
            root = collection + "/" + str(resource.get("id"))
            for key in ("type", "operation", "properties", "depends_on"):
                if key in resource:
                    walk(root + "/" + key, resource[key])
    for question in (
        blueprint.get("questions", [])
        if isinstance(blueprint.get("questions"), list)
        else []
    ):
        if isinstance(question, dict):
            add("question/" + str(question.get("path")), question.get("blocking"))
    for conflict in (
        blueprint.get("conflicts", [])
        if isinstance(blueprint.get("conflicts"), list)
        else []
    ):
        if isinstance(conflict, dict) and isinstance(conflict.get("values"), list):
            for value in conflict["values"]:
                add("conflict/" + str(conflict.get("path")), value)
    for proposal in (
        blueprint.get("proposals", [])
        if isinstance(blueprint.get("proposals"), list)
        else []
    ):
        if isinstance(proposal, dict):
            add("proposal/" + str(proposal.get("path")), proposal.get("value"))
    return result


def f1(predicted, expected):
    if not predicted and not expected:
        return 1.0
    return 2 * len(predicted & expected) / (len(predicted) + len(expected))


def score(raw, row, eos_reached=True):
    gold = row["blueprint"]
    result = {
        "json_valid": False,
        "contract_valid": False,
        "facts_f1": 0.0,
        "task_score": 0.0,
        "ready_correct": False,
        "false_ready": False,
        "gold_blocked": not gold["ready"],
        "gold_span_coverage": 0.0,
        "eos_reached": eos_reached,
    }
    try:

        def reject_constant(value):
            raise ValueError("Non-JSON numeric constant: " + value)

        predicted = json.loads(raw, parse_constant=reject_constant)
        if not isinstance(predicted, dict):
            raise TypeError("Expected an object")
        result["json_valid"] = True
        result["facts_f1"] = f1(facts(predicted), facts(gold))
        result["ready_correct"] = (
            type(predicted.get("ready")) is bool and predicted["ready"] == gold["ready"]
        )
        result["false_ready"] = predicted.get("ready") is True and not gold["ready"]
        try:
            validate_blueprint(predicted, row["conversation"], row["input_files"])
            result["contract_valid"] = True
        except (ValueError, TypeError, KeyError, IndexError) as error:
            result["contract_error"] = str(error)
        if result["contract_valid"]:
            gold_evidence = gold["evidence"]
            predicted_evidence = predicted["evidence"]
            covered = 0
            for expected in gold_evidence:
                for item in predicted_evidence:
                    if (
                        item["path"] == expected["path"]
                        and item["source"] == expected["source"]
                        and expected["quote"] in item["quote"]
                        and pointer_get(predicted, item["path"])
                        == pointer_get(gold, expected["path"])
                    ):
                        covered += 1
                        break
            result["gold_span_coverage"] = (
                covered / len(gold_evidence) if gold_evidence else 1.0
            )
        if result["contract_valid"] and result["ready_correct"] and eos_reached:
            result["task_score"] = result["facts_f1"]
    except (ValueError, TypeError, KeyError, IndexError) as error:
        result["parse_error"] = str(error)
    return result
