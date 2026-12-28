"""Finite JSON choices for the Planner. Shared by Transformers inference and the Kaggle probe."""
import json


def allowed_tokens(tokenizer, choices, prompt_length):
    """Constrain greedy decoding to a single full JSON object from the server's allowlist."""
    if not isinstance(choices, list) or not 1 <= len(choices) <= 3:
        raise ValueError("Expected one to three Planner choices")
    eos = tokenizer.eos_token_id
    tree = {}
    for choice in choices:
        if not isinstance(choice, dict):
            raise ValueError("Invalid Planner choice")
        text = json.dumps(choice, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        tokens = tokenizer.encode(text, add_special_tokens=False)
        if not tokens or len(tokens) > 128 or eos in tokens or tokenizer.decode(tokens) != text:
            raise ValueError("Choice does not round-trip with this tokenizer")
        node = tree
        for token in tokens:
            node = node.setdefault(token, {})
        node[eos] = {}

    def permitted(batch, ids):
        node = tree
        for token in ids[prompt_length:].tolist():
            node = node[token]
        return list(node)

    return permitted


def compact_reference(reference):
    """Preserve the audit artifact separately. Bound untrusted text in the model context."""
    if reference.get("trust") != "reference_data_only":
        return reference
    text = reference["text"]
    try:
        content = json.loads(text)
        if isinstance(content, dict):
            content = content.get("content", content)
        if isinstance(content, dict):
            content = content.get("result", content)
        if isinstance(content, list):
            summaries = []
            for item in content[:3]:
                if isinstance(item, dict):
                    fields = [item.get(key) for key in ("title", "context", "description", "url")]
                    summaries.append(" ".join(s for s in fields if isinstance(s, str))[:280])
            text = "\n".join(filter(None, summaries)) or text
    except (ValueError, RecursionError):
        pass
    return {**reference, "text": text[:900]}
