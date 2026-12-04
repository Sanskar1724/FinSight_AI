"""A small client for OpenAI-compatible chat APIs with tool calling.

One client covers every free option the app supports, because Gemini, Groq
and Ollama all speak the OpenAI ``/chat/completions`` format:

- ``gemini``: Google's free Gemini API (default model ``gemini-3.5-flash-lite``).
- ``groq``: Groq's free tier (default model ``openai/gpt-oss-20b``).
- ``openai`` / ``compatible``: any other OpenAI-compatible endpoint.
- Privacy mode: a local model served by Ollama on the same machine
  (``LOCAL_AI_BASE_URL``, default ``qwen2.5:7b-instruct``), so no ledger data
  leaves the server.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import settings

PRESETS: dict[str, tuple[str, str]] = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.5-flash-lite"),
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-20b"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
}
# Names accepted for "any OpenAI-compatible endpoint".
PRESETS["openai-compatible"] = PRESETS["compatible"] = PRESETS["openai"]


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    base_url: str
    api_key: str
    model: str
    local: bool = False


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, payload: dict[str, Any] | None) -> None:
        self.calls += 1
        if not payload:
            return
        self.prompt_tokens += int(payload.get("prompt_tokens") or 0)
        self.completion_tokens += int(payload.get("completion_tokens") or 0)


@dataclass
class LLMReply:
    content: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    raw_message: dict[str, Any] = field(default_factory=dict)


def hosted_provider() -> ProviderConfig | None:
    name = (settings.ai_provider or "").lower().strip()
    key = settings.ai_api_key.strip()
    if not key:
        return None
    if name not in PRESETS:
        return None
    default_url, default_model = PRESETS[name]
    return ProviderConfig(
        name=name,
        base_url=settings.ai_base_url.strip() or default_url,
        api_key=key,
        model=settings.ai_model.strip() or default_model,
    )


def local_provider() -> ProviderConfig | None:
    base_url = settings.local_ai_base_url.strip()
    if not base_url:
        return None
    return ProviderConfig(
        name="local",
        base_url=base_url,
        api_key=settings.local_ai_api_key or "local",
        model=settings.local_ai_model,
        local=True,
    )


def resolve_provider(privacy_mode: bool) -> ProviderConfig | None:
    """The model to use, or None for the deterministic engine.

    Privacy mode never falls back to a hosted model.
    """
    if privacy_mode:
        return local_provider()
    return hosted_provider()


def chat(
    provider: ProviderConfig,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int = 700,
    temperature: float = 0.1,
    usage: Usage | None = None,
    json_mode: bool = False,
) -> LLMReply:
    payload: dict[str, Any] = {
        "model": provider.model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "messages": messages,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {
        "Authorization": f"Bearer {provider.api_key}",
        "Content-Type": "application/json",
    }
    endpoint = provider.base_url.rstrip("/") + "/chat/completions"
    timeout = settings.local_ai_timeout_seconds if provider.local else settings.ai_timeout_seconds
    with httpx.Client(timeout=timeout) as client:
        response = client.post(endpoint, headers=headers, json=payload)
        response.raise_for_status()
        data = response.json()
    if usage is not None:
        usage.add(data.get("usage"))
    message = data["choices"][0]["message"]
    content = message.get("content") or ""
    if isinstance(content, list):  # some providers return content parts
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return LLMReply(
        content=content.strip(),
        tool_calls=list(message.get("tool_calls") or []),
        raw_message=message,
    )
