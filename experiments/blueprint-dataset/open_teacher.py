"""Bounded open-weight conversation composition on Kaggle GPU; no API secrets."""

import argparse
import hashlib
import json
import time
from collections import Counter
from importlib.metadata import version
from pathlib import Path

from blueprint_data import digest
from supervision import assignment, finish_assignment

MODEL = "unsloth/Qwen3-8B-unsloth-bnb-4bit"
REVISION = "62efd7f9d748e394734a7adae2adf96e13a2abc8"
PILOT = (
    ("bridge-isolated_vpc-terraform", "en", "complete_request"),
    ("bridge-private_versioned_bucket-cloudformation", "vi", "complete_request"),
    ("bridge-isolated_vpc-terraform", "vi", "missing_detail"),
    ("bridge-isolated_vpc-cloudformation", "en", "contradiction"),
    ("bridge-private_versioned_bucket-terraform", "vi", "correction"),
    ("bridge-private_versioned_bucket-cloudformation", "en", "short_followup"),
    ("bridge-isolated_instance-terraform", "vi", "code_edit"),
    ("bridge-isolated_vpc-cloudformation", "en", "assistant_proposal"),
)


def composition_schema(planned):
    def obj(properties):
        return {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }

    message = obj(
        {
            "role": {"type": "string", "enum": sorted(set(planned["expected_roles"]))},
            "content": {"type": "string", "minLength": 1, "maxLength": 16000},
        }
    )
    quotes = obj(
        {
            fact["id"]: obj(
                {
                    "source": {"type": "string", "enum": [fact["required_source"]]},
                    "quote": {"type": "string", "minLength": 1, "maxLength": 2000},
                }
            )
            for fact in planned["facts"]
        }
    )
    return obj(
        {
            "conversation": {
                "type": "array",
                "minItems": len(planned["expected_roles"]),
                "maxItems": len(planned["expected_roles"]),
                "items": message,
            },
            "quotes": quotes,
        }
    )


def pilot_jobs(seeds):
    by_id = {row["id"]: row for row in seeds}
    return [
        (by_id[identifier], language, scenario)
        for identifier, language, scenario in PILOT
    ]


class Composer:
    def __init__(self, context_limit=12288):
        import torch
        from lmformatenforcer.integrations.transformers import (
            build_token_enforcer_tokenizer_data,
        )
        from transformers import AutoConfig, AutoModelForCausalLM, AutoTokenizer

        if not Path("/kaggle/working").is_dir() or not torch.cuda.is_available():
            raise RuntimeError("This model job requires a Kaggle CUDA GPU")
        self.torch, self.context_limit = torch, context_limit
        torch.cuda.set_device(0)
        self.tokenizer = AutoTokenizer.from_pretrained(
            MODEL, revision=REVISION, token=False, trust_remote_code=False
        )
        config = AutoConfig.from_pretrained(
            MODEL, revision=REVISION, token=False, trust_remote_code=False
        )
        if config.quantization_config.get("quant_method") != "bitsandbytes":
            raise ValueError("Unexpected quantization metadata")
        # Tesla T4 uses FP16 compute. Preserve the publisher's quantized-layer exclusions.
        config.quantization_config["bnb_4bit_compute_dtype"] = "float16"
        self.model = AutoModelForCausalLM.from_pretrained(
            MODEL,
            revision=REVISION,
            token=False,
            config=config,
            dtype=torch.float16,
            device_map={"": 0},
            trust_remote_code=False,
            attn_implementation="sdpa",
        )
        self.model.eval()
        self.tokenizer_data = build_token_enforcer_tokenizer_data(self.tokenizer)

    def generate(self, messages, schema, seed, max_new_tokens=4096):
        from lmformatenforcer import JsonSchemaParser
        from lmformatenforcer.integrations.transformers import (
            build_transformers_prefix_allowed_tokens_fn,
        )

        torch = self.torch
        torch.manual_seed(seed)
        inputs = self.tokenizer.apply_chat_template(
            messages,
            add_generation_prompt=True,
            enable_thinking=False,
            tokenize=True,
            return_dict=True,
            return_tensors="pt",
        ).to(self.model.device)
        length = inputs["input_ids"].shape[-1]
        if length + max_new_tokens > self.context_limit:
            raise ValueError(
                "Teacher input exceeds context cap; no truncation performed"
            )
        prefix = build_transformers_prefix_allowed_tokens_fn(
            self.tokenizer_data, JsonSchemaParser(schema)
        )
        started = time.perf_counter()
        with torch.inference_mode():
            generated = self.model.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                max_time=300,
                do_sample=True,
                temperature=0.4,
                top_p=0.9,
                top_k=20,
                use_cache=True,
                pad_token_id=self.tokenizer.eos_token_id,
                prefix_allowed_tokens_fn=prefix,
            )
        tokens = generated[0, length:]
        text = self.tokenizer.decode(tokens, skip_special_tokens=True)
        eos = self.model.generation_config.eos_token_id
        eos = [eos] if isinstance(eos, int) else eos or []
        record = {
            "messages": messages,
            "response_schema": schema,
            "output": text,
            "input_tokens": length,
            "output_tokens": len(tokens),
            "elapsed_seconds": time.perf_counter() - started,
            "eos_reached": bool(len(tokens) and int(tokens[-1]) in eos),
            "seed": seed,
            "enable_thinking": False,
            "decoding": "sampled_with_json_schema_constraints",
        }
        return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-wall-seconds", type=int, default=4500)
    args = parser.parse_args()
    if not Path("/kaggle/working").is_dir() or not args.output.resolve().is_relative_to(
        Path("/kaggle/working")
    ):
        raise ValueError("Open-weight generation must write to Kaggle working output")
    if not 600 <= args.max_wall_seconds <= 4500:
        raise ValueError("Pilot exceeds its explicit GPU runtime cap")
    args.output.mkdir(parents=True, exist_ok=False)
    raw_root = args.output / "raw-calls"
    raw_root.mkdir()
    started = time.perf_counter()
    seeds = [json.loads(line) for line in args.seeds.read_text().splitlines() if line]
    jobs = pilot_jobs(seeds)
    records = []
    manifest = {
        "schema": "magi.open-teacher-pilot.v1",
        "purpose": "dataset_conversation_composition",
        "teacher_model": MODEL,
        "teacher_revision": REVISION,
        "teacher_artifact_license": "Apache-2.0",
        "quantization_publisher": "Unsloth",
        "original_base": "Qwen/Qwen3-8B",
        "original_base_exact_revision": None,
        "max_examples": len(jobs),
        "max_output_tokens_per_call": 4096,
        "max_generation_seconds_per_case": 300,
        "max_wall_seconds": args.max_wall_seconds,
        "source_sha256": hashlib.sha256(args.seeds.read_bytes()).hexdigest(),
        "training_ready": False,
        "student_benchmark_started": False,
        "student_training_started": False,
        "api_calls": 0,
        "independent_human_review": False,
    }
    (args.output / "pilot-plan.json").write_text(json.dumps(manifest, indent=2))
    composer = Composer()
    environment = {
        "packages": {
            name: version(name)
            for name in (
                "torch",
                "transformers",
                "accelerate",
                "bitsandbytes",
                "lm-format-enforcer",
                "python-hcl2",
            )
        },
        "gpu": composer.torch.cuda.get_device_name(0),
        "gpu_count": composer.torch.cuda.device_count(),
        "quantization_config": composer.model.config.quantization_config,
        "compute_dtype": "float16",
        "training_started": False,
    }
    (args.output / "environment.json").write_text(
        json.dumps(environment, indent=2, default=str)
    )
    for index, (seed, language, scenario) in enumerate(jobs):
        if time.perf_counter() - started > args.max_wall_seconds - 330:
            break
        identifier = seed["id"] + ":" + language + ":" + scenario
        row = {
            "id": identifier,
            "task": "intake",
            "seed_id": seed["id"],
            "family": seed["family"],
            "language": language,
            "scenario": scenario,
            "provenance": seed["provenance"],
            "split": "UNASSIGNED_PENDING_FINAL_AUDIT",
            "teacher": MODEL,
            "teacher_revision": REVISION,
            "construction_method": "fixed_blueprint_fact_composition_v2",
            "label_origin": "source_constructed_blueprint_with_open_weight_composition",
            "status": "QUARANTINED",
            "independent_human_review": False,
            "training_ready": False,
        }
        try:
            planned = assignment(seed, language, scenario)
            visible = {
                name: value
                for name, value in planned.items()
                if name not in {"blueprint", "input_files"}
            }
            if scenario == "code_edit":
                visible["input_files"] = planned["input_files"]
            prompt = (
                Path(__file__).parent / "prompts/compose-request-v2.md"
            ).read_text()
            messages = [
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(visible, ensure_ascii=False)},
            ]
            response = composer.generate(
                messages, composition_schema(planned), 20261220 + index
            )
            (raw_root / (digest(identifier) + ".json")).write_text(
                json.dumps(response, ensure_ascii=False, indent=2)
            )
            if not response["eos_reached"]:
                raise ValueError("Teacher did not terminate with EOS within its limits")
            completed = finish_assignment(planned, json.loads(response["output"]))
            row.update(completed, status="STRUCTURALLY_VALID_PENDING_SEMANTIC_REVIEW")
        except (ValueError, TypeError, KeyError, IndexError) as error:
            row["validation_error"] = str(error)
        records.append(row)
        (args.output / "examples.jsonl").write_text(
            "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in records)
        )
        print(
            json.dumps(
                {key: row[key] for key in ("id", "status")}
                | {"completed": len(records), "planned": len(jobs)}
            ),
            flush=True,
        )
    manifest.update(
        completed_examples=len(records),
        status_counts=dict(Counter(row["status"] for row in records)),
        elapsed_seconds=time.perf_counter() - started,
        complete=len(records) == len(jobs),
        next_gate="Independent semantic review of every pilot example before corpus expansion",
    )
    (args.output / "pilot-result.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2)
    )
    print(json.dumps(manifest), flush=True)


if __name__ == "__main__":
    main()
