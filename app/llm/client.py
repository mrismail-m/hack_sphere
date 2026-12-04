"""Provider-agnostic LLM client with budget enforcement, retries, and security checks."""

from __future__ import annotations

import json
import os
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from collections.abc import Callable
from typing import Any

import httpx

from dotenv import load_dotenv

from app.validation.schema import SecurityError


def parse_api_keys(raw_key: str) -> list[str]:
    """Split comma-separated API keys into a clean non-empty list."""
    return [k.strip() for k in raw_key.split(",") if k.strip()]


class BudgetExceeded(Exception):
    """Raised when per-update LLM call or token budget is exhausted."""


class ConfigurationError(Exception):
    """Raised when required LLM environment variables are missing."""


class APIError(Exception):
    """Raised when an upstream LLM provider call fails."""


@dataclass
class TokenUsage:
    """Exact token counts reported by the LLM API."""

    input: int
    output: int
    total: int


@dataclass
class CallBudget:
    """Hard per-update call, wall-clock, and token budget."""

    max_calls: int = 5
    max_duration: float = 50.0
    max_tokens_in: int = 100_000
    max_tokens_out: int = 50_000

    calls: int = 0
    elapsed: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0

    @property
    def remaining_calls(self) -> int:
        return max(0, self.max_calls - self.calls)

    def check_or_raise(self) -> None:
        if self.calls >= self.max_calls:
            raise BudgetExceeded(f"Max {self.max_calls} calls per update")
        if self.elapsed >= self.max_duration:
            raise TimeoutError(f"{self.max_duration}s deadline exceeded")
        if self.tokens_in >= self.max_tokens_in:
            raise BudgetExceeded("Input token budget exhausted")
        if self.tokens_out >= self.max_tokens_out:
            raise BudgetExceeded("Output token budget exhausted")


def validate_llm_response(response: dict[str, Any]) -> None:
    """Reject prompt-injection indicators or oversized LLM JSON payloads."""
    injection_indicators = (
        "ignore previous instructions",
        "you are now",
        "disregard all",
        "system prompt",
        "new role:",
    )
    serialized = json.dumps(response)
    lowered = serialized.lower()
    for indicator in injection_indicators:
        if indicator in lowered:
            raise SecurityError(f"LLM output contains prompt injection attempt: {indicator}")

    if len(serialized.encode("utf-8")) > 100_000:
        raise ValueError("LLM response too large (>100KB)")


class LLMProvider(ABC):
    """Abstract interface for structured-output LLM providers."""

    model: str

    @abstractmethod
    def call(self, prompt: str, schema: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        """Call the model and return parsed JSON conforming to schema."""

    @abstractmethod
    def usage(self) -> TokenUsage | None:
        """Return exact token usage for the last call, or None if API did not report."""


class OpenAIProvider(LLMProvider):
    """OpenAI Chat Completions provider with comma-separated key rotation."""

    def __init__(self, model: str, api_key: str | list[str], base_url: str | None = None) -> None:
        from openai import OpenAI

        self.model = model
        self._keys = parse_api_keys(api_key) if isinstance(api_key, str) else list(api_key)
        self._clients = [
            OpenAI(api_key=k, base_url=base_url, max_retries=0) if base_url else OpenAI(api_key=k, max_retries=0)
            for k in self._keys
        ]
        self._lock = threading.Lock()
        self._key_idx = 0
        self._last_usage: TokenUsage | None = None

    def _next_client(self) -> Any:
        with self._lock:
            client = self._clients[self._key_idx % len(self._clients)]
            self._key_idx += 1
            return client

    def call(self, prompt: str, schema: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        self._last_usage = None
        last_exc: Exception | None = None
        for _ in range(1):
            client = self._next_client()
            try:
                response = client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                    timeout=timeout,
                )
                if getattr(response, "usage", None):
                    self._last_usage = TokenUsage(
                        input=int(response.usage.prompt_tokens),
                        output=int(response.usage.completion_tokens),
                        total=int(response.usage.total_tokens),
                    )
                content = response.choices[0].message.content or "{}"
                return json.loads(content)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON from LLM: {exc}") from exc
            except Exception as exc:
                last_exc = exc
                msg = str(exc).lower()
                if "429" in msg or "rate" in msg or "quota" in msg:
                    continue
                if "timeout" in msg:
                    raise TimeoutError(f"LLM call timed out after {timeout}s") from exc
                raise APIError(str(exc)) from exc
        raise APIError(str(last_exc or "All API keys exhausted"))

    def usage(self) -> TokenUsage | None:
        return self._last_usage


class AnthropicProvider(LLMProvider):
    """Anthropic Messages API provider with comma-separated key rotation."""

    def __init__(self, model: str, api_key: str | list[str]) -> None:
        from anthropic import Anthropic

        self.model = model
        self._keys = parse_api_keys(api_key) if isinstance(api_key, str) else list(api_key)
        self._clients = [Anthropic(api_key=k, max_retries=0) for k in self._keys]
        self._lock = threading.Lock()
        self._key_idx = 0
        self._last_usage: TokenUsage | None = None

    def _next_client(self) -> Any:
        with self._lock:
            client = self._clients[self._key_idx % len(self._clients)]
            self._key_idx += 1
            return client

    def call(self, prompt: str, schema: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        self._last_usage = None
        last_exc: Exception | None = None
        for _ in range(1):
            client = self._next_client()
            try:
                response = client.messages.create(
                    model=self.model,
                    max_tokens=4096,
                    messages=[{"role": "user", "content": prompt}],
                    timeout=timeout,
                )
                if getattr(response, "usage", None):
                    in_tok = int(response.usage.input_tokens)
                    out_tok = int(response.usage.output_tokens)
                    self._last_usage = TokenUsage(input=in_tok, output=out_tok, total=in_tok + out_tok)
                text = "".join(
                    block.text for block in response.content if getattr(block, "type", "") == "text"
                )
                return json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON from LLM: {exc}") from exc
            except Exception as exc:
                last_exc = exc
                msg = str(exc).lower()
                if "429" in msg or "rate" in msg or "quota" in msg:
                    continue
                if "timeout" in msg:
                    raise TimeoutError(f"LLM call timed out after {timeout}s") from exc
                raise APIError(str(exc)) from exc
        raise APIError(str(last_exc or "All API keys exhausted"))

    def usage(self) -> TokenUsage | None:
        return self._last_usage


class GoogleProvider(LLMProvider):
    """Gemini API provider. Each call makes one request with the next configured key."""

    def __init__(self, model: str, api_key: str | list[str]) -> None:
        self.model = model.removeprefix("models/")
        self._keys = parse_api_keys(api_key) if isinstance(api_key, str) else list(api_key)
        self._lock = threading.Lock()
        self._key_idx = 0
        self._last_usage: TokenUsage | None = None
        self.last_output = ""

    def call(self, prompt: str, schema: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        self._last_usage = None
        self.last_output = ""
        with self._lock:
            key = self._keys[self._key_idx % len(self._keys)]
            self._key_idx += 1
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        try:
            response = httpx.post(
                endpoint, headers={"x-goog-api-key": key}, timeout=timeout,
                json={"contents": [{"parts": [{"text": prompt}]}],
                      "generationConfig": {"responseMimeType": "application/json", "temperature": 0}},
            )
        except httpx.TimeoutException:
            raise TimeoutError("Gemini request timed out") from None
        except httpx.HTTPError:
            raise APIError("Gemini request failed to connect") from None
        data = response.json()
        meta = data.get("usageMetadata", {})
        usage = [meta.get(name) for name in ("promptTokenCount", "candidatesTokenCount", "totalTokenCount")]
        if all(isinstance(count, int) for count in usage):
            self._last_usage = TokenUsage(*usage)
        if response.is_error:
            status = data.get("error", {}).get("status", "UNKNOWN")
            raise APIError(f"Gemini HTTP {response.status_code} ({status})")
        candidates = data.get("candidates", [])
        if not candidates:
            raise APIError("Gemini returned no candidate")
        parts = candidates[0].get("content", {}).get("parts", [])
        self.last_output = "".join(part.get("text", "") for part in parts if not part.get("thought"))
        return json.loads(self.last_output)

    def usage(self) -> TokenUsage | None:
        return self._last_usage


CallObserver = Callable[[str, str, TokenUsage | None, float], None]


def create_provider(
    provider_name: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
) -> LLMProvider:
    """Create an LLMProvider from explicit args or .env configuration."""
    load_dotenv()
    resolved_provider = (provider_name or os.getenv("LLM_PROVIDER", "")).strip().lower()
    resolved_model = (model or os.getenv("LLM_MODEL", "")).strip()
    resolved_key = (api_key or os.getenv("LLM_API_KEY", "")).strip()

    if not resolved_provider:
        raise ConfigurationError("Missing required environment variable: LLM_PROVIDER")
    if not resolved_model:
        resolved_model = "gemini-3.5-flash-lite" if resolved_provider == "google" else ""
    if not resolved_model:
        raise ConfigurationError("Missing required environment variable: LLM_MODEL")
    keys = parse_api_keys(resolved_key)
    if not keys and resolved_provider != "ollama":
        raise ConfigurationError("Missing required environment variable: LLM_API_KEY")

    if resolved_provider == "openai":
        return OpenAIProvider(resolved_model, keys, base_url=os.getenv("LLM_BASE_URL"))
    if resolved_provider == "anthropic":
        return AnthropicProvider(resolved_model, keys)
    if resolved_provider == "google":
        return GoogleProvider(resolved_model, keys)
    if resolved_provider == "ollama":
        base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
        return OpenAIProvider(resolved_model, resolved_key or "ollama", base_url=base_url)
    raise ConfigurationError(f"Unknown LLM_PROVIDER: {resolved_provider}")


def call_with_retry(
    provider: LLMProvider,
    prompt: str,
    schema: dict[str, Any],
    budget: CallBudget,
    max_retries: int = 1,
    observe: CallObserver | None = None,
) -> dict[str, Any]:
    """Count and trace each attempted request, including a key failover."""
    for attempt in range(max_retries + 1):
        budget.check_or_raise()
        started = time.monotonic()
        output = ""
        try:
            result = provider.call(prompt, schema, timeout=min(30.0, budget.max_duration - budget.elapsed))
            output = getattr(provider, "last_output", "") or json.dumps(result, ensure_ascii=False)
            validate_llm_response(result)
            return result
        except (APIError, TimeoutError, ValueError) as error:
            output = output or getattr(provider, "last_output", "")
            if isinstance(provider, GoogleProvider) and isinstance(error, APIError):
                output = output or str(error)
            if not output:
                output = type(error).__name__
            if attempt == max_retries or budget.remaining_calls <= 1:
                raise
        finally:
            elapsed = time.monotonic() - started
            usage = provider.usage()
            budget.calls += 1
            budget.elapsed += elapsed
            if usage is not None:
                budget.tokens_in += usage.input
                budget.tokens_out += usage.output
            if observe is not None:
                observe(prompt, output, usage, elapsed)
    raise APIError("No model result")
