"""Canonical requirements facts, explicit uncertainties and grounded assumptions."""

from typing import Any


def _object(properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties) if required is None else required,
        "additionalProperties": False,
    }


TEXT = {"type": "string", "minLength": 1}
NUMBER = {"type": "number"}
INTEGER = {"type": "integer"}
BOOLEAN = {"type": "boolean"}
TEXTS = {"type": "array", "items": TEXT, "uniqueItems": True}
FIELDS = {
    "networking": {
        "vpc_cidr": TEXT,
        "subnet_cidrs": TEXTS,
        "access": TEXT,
        "existing_vpc_id": TEXT,
        "existing_resources_only": BOOLEAN,
        "public_ip": BOOLEAN,
        "nat": BOOLEAN,
    },
    "compute": {"instance_type": TEXT, "count": INTEGER, "ami": TEXT, "runtime": TEXT},
    "storage": {
        "bucket_name": TEXT,
        "bucket_count": INTEGER,
        "versioning": BOOLEAN,
        "database_engine": TEXT,
        "retention_days": INTEGER,
    },
    "security": {
        "encryption": TEXT,
        "kms_key_id": TEXT,
        "public_access": BOOLEAN,
        "inbound_ports": {"type": "array", "items": INTEGER},
        "ssh": BOOLEAN,
        "iam_policy": TEXT,
        "tls": BOOLEAN,
    },
    "ha_dr": {
        "multi_az": BOOLEAN,
        "availability_percent": NUMBER,
        "rpo_minutes": NUMBER,
        "rto_minutes": NUMBER,
        "backup_region": TEXT,
    },
    "scale": {
        "min_instances": INTEGER,
        "max_instances": INTEGER,
        "requests_per_second": NUMBER,
        "peak_requests_per_second": NUMBER,
        "concurrent_users": INTEGER,
        "monthly_active_users": INTEGER,
    },
    "budget": {
        "maximum_monthly_usd": NUMBER,
        "hard_limit": BOOLEAN,
        "preference": TEXT,
    },
    "constraints": {
        "application": TEXT,
        "output_format": TEXT,
        "data_residency": TEXT,
        "no_aws_apply": BOOLEAN,
        "existing_resources_only": BOOLEAN,
        "deployment": TEXT,
        "delivery": TEXT,
        "region_preference": TEXT,
    },
}
SPEC_SCHEMA = _object(
    {
        "services": TEXTS,
        "region": {"type": ["string", "null"]},
        **{name: _object(fields, []) for name, fields in FIELDS.items()},
        "assumptions": {
            "type": "array",
            "items": _object(
                {"field": TEXT, "value": {}, "reason": TEXT, "assumed": {"const": True}}
            ),
        },
        "conflicts": {
            "type": "array",
            "items": _object(
                {
                    "field": TEXT,
                    "values": {"type": "array", "minItems": 2},
                    "evidence": TEXTS,
                }
            ),
        },
        "questions": {
            "type": "array",
            "maxItems": 10,
            "items": _object({"field": TEXT, "question": TEXT}),
        },
        "evidence": {"type": "object", "additionalProperties": TEXTS},
    }
)
SPEC_SCHEMA["$schema"] = "https://json-schema.org/draft/2020-12/schema"


def empty_spec() -> dict[str, Any]:
    """Return a fresh spec with unknown region and no invented requirements."""
    return {
        "services": [],
        "region": None,
        **{field: {} for field in FIELDS},
        "assumptions": [],
        "conflicts": [],
        "questions": [],
        "evidence": {},
    }


def validate_spec(value: Any) -> dict[str, Any]:
    """Validate shape only; source support and correctness are independent checks."""
    from jsonschema import Draft202012Validator

    errors = sorted(
        Draft202012Validator(SPEC_SCHEMA).iter_errors(value),
        key=lambda error: str(list(error.path)),
    )
    if errors:
        raise ValueError(
            "; ".join(f"{list(error.path)}: {error.message}" for error in errors[:5])
        )
    return value
