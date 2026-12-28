"""Private Kaggle worker. prepare_planner.py supplies the synthetic CASES and PROMPT."""
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

os.environ.update(USE_TF="0", USE_FLAX="0", TOKENIZERS_PARALLELISM="false", HF_HUB_DISABLE_XET="1")
subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                       "transformers==4.51.3", "accelerate==1.6.0", "mcp==1.30.0"])

import torch
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from transformers import AutoModelForCausalLM, AutoTokenizer

MODEL = "Qwen/Qwen2.5-3B-Instruct"
REVISION = "aa8e72537993ba99e69dfaafa59ed015b17504d1"
TOOL = "search_aws_documentation"
GUIDANCE = """
When tool_results is empty, copy the first lookup object in allowed_responses.
After a lookup, copy the final object from allowed_responses."""
tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION, trust_remote_code=False)
model = AutoModelForCausalLM.from_pretrained(MODEL, revision=REVISION, torch_dtype=torch.float32 if CPU else torch.float16,
        device_map={"": "cpu" if CPU else 0}, trust_remote_code=False, attn_implementation="sdpa").eval()


def generate(prompt, context):
    messages = [{"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False)}]
    inputs = tokenizer.apply_chat_template(messages, add_generation_prompt=True, tokenize=True,
                                           return_dict=True, return_tensors="pt").to(model.device)
    with torch.inference_mode():
        output = model.generate(**inputs, max_new_tokens=129, do_sample=False, use_cache=True,
                                prefix_allowed_tokens_fn=allowed_tokens(tokenizer, context["allowed_responses"],
                                                                        inputs["input_ids"].shape[-1]),
                                max_time=180 if CPU else 60, pad_token_id=tokenizer.eos_token_id)
    tokens = output[0, inputs["input_ids"].shape[-1]:]
    return tokenizer.decode(tokens, skip_special_tokens=True)


async def docs(spec):
    services = [name for name, key in [("Amazon VPC", "vpc"), ("Amazon EC2", "ec2"), ("Amazon S3", "s3")]
                if spec.get(key)]
    query = " ".join(services) + " private access security versioning"
    async with asyncio.timeout(20):
        async with streamablehttp_client("https://knowledge-mcp.global.api.aws") as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                names = [item.name for item in (await session.list_tools()).tools]
                operation = next(name for name in names if name in ("search_documentation", "aws___search_documentation"))
                response = await session.call_tool(operation, {"search_phrase": query, "limit": 3})
                text = "\n".join(block.text for block in response.content if block.type == "text")
                if response.isError or not text.strip() or len(text.encode()) > 262144:
                    raise ValueError("MCP response rejected")
                return {"source": "aws-knowledge", "text": text[:12000], "trust": "reference_data_only"}


def probe(context, prompt, row):
    for step in range(2):
        raw = generate(prompt, context)
        row["outputs"].append(raw[:4000])
        try:
            action = json.loads(raw)
        except ValueError:
            return "invalid_json"
        if action in ({"lookup": TOOL}, {"action": "call_tool", "tool": TOOL, "arguments": {}}):
            if step:
                return "duplicate"
            row["selected"] = True
            try:
                result = asyncio.run(docs(context["requirements"]))
                status = "ok"
            except Exception as exc:
                result = {"error": "MCP_UNAVAILABLE"}
                status = "error"
                row["error_type"] = type(exc).__name__
            row["mcp"] = status
            context["tool_results"].append({"tool": TOOL, "status": status, "result": compact_reference(result)})
            context["available_tools"] = []
            context["allowed_responses"] = [{"action": "final", "design": context["allowed_design"]}]
            continue
        expected = context["allowed_design"]
        if action == {"action": "final", "design": expected} or action == expected:
            return "valid_design"
        return "unexpected_action"


report = {"constrained": True, "model": MODEL, "revision": REVISION, "gpu": None if CPU else torch.cuda.get_device_name(0), "cases": []}
for variant, prompt in [("baseline", PROMPT), ("explicit", PROMPT + GUIDANCE)]:
    for case, values in CASES.items():
        row = {"variant": variant, "case": case, "selected": False, "mcp": "skipped", "outputs": []}
        row["status"] = probe(deepcopy(values), prompt, row)
        report["cases"].append(row)
        print({k: v for k, v in row.items() if k != "outputs"}, flush=True)
        Path("planner-report.json").write_text(json.dumps(report, indent=2))
