"""Recorded model requests and resume caching; credentials never enter artifacts."""

import hashlib
import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter


@dataclass
class JsonClient:
    model_id: str
    key: str = field(repr=False)
    cache: Path = Path(".iac-agent/requirements-cache")
    endpoint: str = "https://api.deepseek.com/chat/completions"
    max_tokens: int = 1024
    temperature: float = 0.0
    timeout: int = 60
    thinking: bool = False
    records: list[dict] = field(default_factory=list, repr=False)

    def complete(
        self, messages: list[dict], *, trial: str, label: str, **options
    ) -> dict:
        """Cache only the same independent trial, never another replicate."""
        payload = {
            "model": self.model_id,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "thinking": {"type": "enabled" if self.thinking else "disabled"},
            **options,
        }
        fingerprint = hashlib.sha256(
            json.dumps(
                {"payload": payload, "trial": trial, "label": label},
                ensure_ascii=False,
                sort_keys=True,
            ).encode()
        ).hexdigest()
        self.cache.mkdir(parents=True, exist_ok=True)
        path = self.cache / (fingerprint + ".json")
        if path.exists():
            row = json.loads(path.read_text())
            row["cache_reused"] = True
            self.records.append(row)
            if row["status"] != "OK":
                raise RuntimeError(row.get("error", "Cached model failure"))
            return row["output"]
        row = {
            "request_sha256": fingerprint,
            "model": self.model_id,
            "label": label,
            "messages": messages,
            "parameters": {
                key: value for key, value in payload.items() if key != "messages"
            },
            "status": "ERROR",
            "cache_reused": False,
        }
        started = perf_counter()
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                result = json.load(response)
            row["usage"] = result.get("usage", {})
            row["served_model"] = result.get("model")
            choice = result["choices"][0]
            row["finish_reason"] = choice.get("finish_reason")
            row["completion"] = choice.get("message", {}).get("content", "")
            if row["finish_reason"] != "stop":
                raise ValueError("Model completion did not finish")
            value = json.loads(row["completion"])
            if not isinstance(value, dict):
                raise TypeError("Model output must be a JSON object")
            row.update(status="OK", output=value)
            return value
        except urllib.error.HTTPError as error:
            row.update(
                http_status=error.code,
                retry_after=error.headers.get("Retry-After"),
                error="Model endpoint returned HTTP " + str(error.code),
            )
            raise RuntimeError(row["error"]) from None
        except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
            row["error"] = (
                str(error) if isinstance(error, ValueError) else type(error).__name__
            )
            raise RuntimeError(row["error"]) from None
        finally:
            row["elapsed_seconds"] = round(perf_counter() - started, 6)
            self.records.append(row)
            with path.open("x") as stream:
                stream.write(json.dumps(row, ensure_ascii=False, indent=2) + "\n")


def baseline_context(user_prompt: str, history: list[dict]) -> tuple[dict, list[dict]]:
    """Use the existing app's model-visible fields, with no labels or case IDs."""
    messages = [*history, {"role": "user", "text": user_prompt}]
    users = [row["text"] for row in messages if row["role"] == "user"]
    brief = {"objective": users[0], "objective_turn": 1} if history else {}
    context = {
        "message": user_prompt,
        "user_turns": [
            {"turn": index, "text": text} for index, text in enumerate(users, 1)
        ],
        "brief": brief,
        "conversation": messages,
        "pending_question": None,
        "current_run": None,
        "attachments": [],
        "user_memory": {},
        "previous_intake": None,
    }
    return context, messages


def legacy_prompt() -> str:
    return (Path(__file__).parent / "prompts/legacy-app-v1.md").read_text()
