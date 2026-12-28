"""Role configuration, bounded transient retries and credential-safe key rotation."""

import json
import os
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import sleep

import yaml

from .runtime import JsonClient


def cost_bounds(usage: dict, prices: dict) -> dict | None:
    """Estimate published price bounds from observed usage, not account billing."""
    if not {"prompt_tokens", "completion_tokens"} <= usage.keys() or not prices:
        return None
    hit = usage.get(
        "prompt_cache_hit_tokens",
        usage.get("prompt_tokens_details", {}).get("cached_tokens", 0),
    )
    miss = usage.get("prompt_cache_miss_tokens", max(0, usage["prompt_tokens"] - hit))
    return {
        name: (
            hit * rate["cache_hit"]
            + miss * rate["input"]
            + usage["completion_tokens"] * rate["output"]
        )
        / 1_000_000
        for name, rate in prices.items()
    }


class RetryingClient:
    """Round robin among configured keys; rotation does not expand account limits."""

    def __init__(self, client, keys, retries=2, prices=None):
        self.client, self._keys, self.retries = client, tuple(keys), retries
        self.prices = prices or {}
        self._cursor = 0

    def __getattr__(self, name):
        return getattr(self.client, name)

    def complete(self, messages, *, trial, label, **options):
        for attempt in range(self.retries + 1):
            self.client.key = self._keys[self._cursor % len(self._keys)]
            slot = self._cursor % len(self._keys)
            self._cursor += 1
            try:
                value = self.client.complete(
                    messages, trial=trial, label=f"{label}/attempt-{attempt}", **options
                )
                row = self.records[-1]
                row.update(key_slot=slot, retry_index=attempt)
                bounds = cost_bounds(row.get("usage", {}), self.prices)
                row["estimated_cost_usd_bounds"] = bounds
                return value
            except RuntimeError:
                row = self.records[-1]
                row.update(key_slot=slot, retry_index=attempt)
                status = row.get("http_status")
                transient = status in {408, 429} or (
                    isinstance(status, int) and status >= 500
                )
                transient = transient or row.get("error") in {
                    "TimeoutError",
                    "URLError",
                    "ConnectionResetError",
                    "RemoteDisconnected",
                }
                if not transient or attempt == self.retries:
                    raise
                delay = min(2**attempt, 30)
                if row.get("retry_after"):
                    try:
                        delay = max(0, float(row["retry_after"]))
                    except ValueError:
                        delay = max(
                            0,
                            (
                                parsedate_to_datetime(row["retry_after"])
                                - datetime.now(UTC)
                            ).total_seconds(),
                        )
                if delay > 30:
                    raise RuntimeError(
                        "Rate limit requires a later retry; Retry-After preserved in raw attempt"
                    ) from None
                row["retry_sleep_seconds"] = delay
                sleep(delay)


class ModelRegistry:
    def __init__(self, path: Path, env: dict, cache: Path):
        self.path, self.env, self.cache = path, env, cache
        self.data = yaml.safe_load(path.read_text())
        if self.data.get("schema") != "magi.requirements-models.v1":
            raise ValueError("Unsupported requirements model registry")

    def profile(self, name: str) -> dict:
        profile = self.data["profiles"][name]
        clients = {}
        roles = {}
        for role in ("extractor", "critic", "synthesizer"):
            alias = profile[role]
            if alias not in clients:
                model = self.data["models"][alias]
                if model["provider"] != "deepseek":
                    raise ValueError(
                        "Local/Kaggle models run through the recorded GPU benchmark, not a hosted fallback"
                    )
                provider = self.data["providers"][model["provider"]]
                if provider["endpoint"] != "https://api.deepseek.com/chat/completions":
                    raise ValueError("Unexpected DeepSeek credential destination")
                single = os.getenv(provider["key_env"]) or self.env.get(
                    provider["key_env"]
                )
                multiple = os.getenv(provider["keys_env"]) or self.env.get(
                    provider["keys_env"]
                )
                keys = json.loads(multiple) if multiple else []
                if not isinstance(keys, list) or any(
                    not isinstance(key, str) or not key.strip() for key in keys
                ):
                    raise ValueError(
                        "Key pool must be a JSON array of nonempty strings"
                    )
                if single:
                    keys.append(single)
                keys = list(dict.fromkeys(keys))
                if not keys:
                    raise ValueError("No configured provider keys")
                client = JsonClient(
                    model["model_id"],
                    keys[0],
                    cache=self.cache,
                    endpoint=provider["endpoint"],
                    max_tokens=model["max_tokens"],
                    temperature=model["temperature"],
                    thinking=model["thinking"],
                    timeout=model["timeout"],
                )
                clients[alias] = RetryingClient(
                    client,
                    keys,
                    retries=provider["retries"],
                    prices=model.get("prices_per_million"),
                )
            roles[role] = clients[alias]
        return roles
