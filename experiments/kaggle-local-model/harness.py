"""Experimental adapters; no expected labels or fixture answers are used here."""

VARIANTS = ("baseline", "lmfe", "lmfe_checklist", 'intake_concise', 'intake_evidence', 'intake_hybrid', 'intake_atomic',
            'prompt_instruction', 'prompt_fewshot', 'prompt_instruction_lmfe', 'prompt_fewshot_lmfe',
            'prompt_legacy_fewshot_lmfe')
LMFE_COMMIT = "48d4708f097846bff957c98986bc4f1561024c25"
ANTHROPIC_COMMIT = "e8af19b80b483eb805b54e1559a3498a32006535"


def uses_constraints(variant):
    return variant not in {'baseline', 'prompt_instruction', 'prompt_fewshot'}

# Original MAGI wording, inspired by Anthropic's feature-list completeness checks.
# This is a prompt ablation, not execution of the Claude Agent SDK.
INTAKE_CHECKLIST = """
Before returning the JSON, check the complete request and ordered answers against this checklist:
1. Preserve every explicit resource, region, instance type, CIDR, count, name, access requirement,
   security setting and versioning choice in the corresponding facts field.
2. Account for every remaining explicit requirement in unsupported when the catalog cannot
   implement it. An otherwise supported resource does not cancel an unsupported requirement.
3. Unknown means omitted. Do not fill missing region, workload or other fields with examples,
   defaults or guesses. A question is preferable to inventing user requirements.
4. Apply the latest explicit answer for its topic, preserving other explicit decisions.
Return only the original facts/unsupported JSON contract, without checklist text.
"""


def report_modes(modes, harnesses):
    return [(mode if harness == "baseline" else mode + "_" + harness, mode, harness)
            for harness in harnesses for mode in modes]


def obj(properties, required=None):
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required,
            "additionalProperties": False}


def string(limit=80):
    return {"type": "string", "minLength": 1, "maxLength": limit}


def nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}


def schema_for(prompt, context):
    """Constrain structure/types, never force an expected solution or user fact."""
    if context.get('intake_mode') == 'atomic':
        return obj({'resources': {'type': 'array', 'maxItems': 3,
                'items': {'type': 'string', 'enum': ['vpc', 'ec2', 's3']}},
            'versioning': {'type': 'string', 'enum': ['on', 'off', 'unspecified']},
            'unsupported': {'type': 'array', 'maxItems': 10,
                'items': {'type': 'integer', 'enum': [row['id'] for row in context['clauses']]}}})
    if "binding_example" in context:
        def shape(value):
            if value is None:
                return {"type": "null"}
            if type(value) is bool:
                return {"type": "boolean"}
            if type(value) is int:
                return {"type": "integer"}
            if type(value) is str:
                return {"type": "string"}
            if type(value) is list:
                return {"type": "array", "items": {"type": "string"}, "maxItems": 4}
            raise ValueError("Unexpected binding type")
        return obj({key: shape(value) for key, value in context["binding_example"].items()})
    if "pending_question" in context:
        return obj({"prompt": string(800), "reason": string(2400)})
    if "request" in context and "answers" in context:
        facts = {key: nullable({"type": "boolean"}) for key in ("vpc", "ec2", "s3", "versioning")}
        facts.update({key: nullable(string()) for key in
                      ("region", "vpc_cidr", "ec2_subnet_cidr", "instance_type", "ami", "bucket_name")})
        facts.update({key: nullable({"type": "integer"}) for key in ("ec2_count", "s3_count")})
        facts["access"] = nullable({"type": "string", "enum":
                                    ["isolated", "ambiguous", "public", "connected", "conflict"]})
        facts["subnet_cidrs"] = nullable({"type": "array", "items": string(60), "maxItems": 20})
        properties = {"facts": obj(facts, []), "unsupported":
                      {"type": "array", "items": string(240), "maxItems": 10}}
        if context.get('intake_mode') == 'hybrid':
            facts = {key: facts[key] for key in ('vpc', 'ec2', 's3', 'versioning', 'access')}
            properties['facts'] = obj(facts, [])
        if context.get('intake_mode') in {'evidence', 'hybrid'}:
            properties['evidence'] = obj({key: string(500) for key in facts}, [])
        return obj(properties)
    if "Planner Agent selecting the architecture" in prompt:
        return obj({"topology": string(), "ec2_subnet_index": nullable({"type": "integer"})})
    raise ValueError("No reviewed constrained-decoding schema for this model call")


class Enforcer:
    def __init__(self, tokenizer):
        from lmformatenforcer.integrations.transformers import build_token_enforcer_tokenizer_data
        self.data = build_token_enforcer_tokenizer_data(tokenizer)

    def prefix(self, schema):
        from lmformatenforcer import JsonSchemaParser
        from lmformatenforcer.integrations.transformers import build_transformers_prefix_allowed_tokens_fn
        # TokenEnforcer derives the string alphabet from the tokenizer, including Vietnamese.
        return build_transformers_prefix_allowed_tokens_fn(self.data, JsonSchemaParser(schema))
