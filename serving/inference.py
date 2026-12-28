"""SageMaker PyTorch inference entry point. Package choices.py alongside this file."""
import json

from choices import allowed_tokens


def model_fn(model_dir):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(model_dir, trust_remote_code=False, local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(model_dir, trust_remote_code=False, local_files_only=True,
                                                use_safetensors=True, torch_dtype=torch.float16)
    return model.to("cuda").eval(), tokenizer


def input_fn(body, content_type):
    if content_type != "application/json" or len(body) > 1024 * 1024:
        raise ValueError("Invalid request")
    data = json.loads(body)
    if (not isinstance(data, dict) or not isinstance(data.get("prompt"), str)
            or not isinstance(data.get("context"), dict) or type(data.get("max_tokens")) is not int
            or not 1 <= data["max_tokens"] <= 4096):
        raise ValueError("Invalid inference settings")
    return data


def predict_fn(data, bundle):
    import torch
    model, tokenizer = bundle
    messages = [{"role": "system", "content": data["prompt"]},
                {"role": "user", "content": json.dumps(data["context"], ensure_ascii=False)}]
    inputs = tokenizer.apply_chat_template(messages, add_generation_prompt=True, tokenize=True,
                                           return_dict=True, return_tensors="pt").to(model.device)
    size = inputs["input_ids"].shape[-1]
    options = {}
    limit = data["max_tokens"]
    if "allowed_responses" in data["context"]:
        options["prefix_allowed_tokens_fn"] = allowed_tokens(tokenizer, data["context"]["allowed_responses"], size)
        limit = min(limit, 129)
    if size + limit > min(16384, model.config.max_position_embeddings):
        raise ValueError("Model context limit exceeded")
    with torch.inference_mode():
        tokens = model.generate(**inputs, max_new_tokens=limit, max_time=50, do_sample=False, use_cache=True,
                                pad_token_id=tokenizer.eos_token_id, **options)[0, size:]
    eos = model.generation_config.eos_token_id
    stopped = len(tokens) and int(tokens[-1]) in (eos if isinstance(eos, list) else [eos])
    return {"text": tokenizer.decode(tokens, skip_special_tokens=True),
            "finish_reason": "stop" if stopped else "length",
            "usage": {"input_tokens": size, "output_tokens": len(tokens)}}


def output_fn(prediction, accept):
    if accept != "application/json":
        raise ValueError("Unsupported response type")
    return json.dumps(prediction, ensure_ascii=False).encode()
