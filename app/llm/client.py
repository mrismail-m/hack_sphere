"""Provider-agnostic LLM client with budget enforcement, retries, and security checks."""

from __future__ import annotations

import json
import os
import threading
import time
import warnings
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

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
            OpenAI(api_key=k, base_url=base_url) if base_url else OpenAI(api_key=k)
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
        for _ in range(len(self._clients)):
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
        self._clients = [Anthropic(api_key=k) for k in self._keys]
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
        for _ in range(len(self._clients)):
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
    """Google Gemini API provider with round-robin rotation across comma-separated keys."""

    def __init__(self, model: str, api_key: str | list[str]) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            import google.generativeai as genai

        self.model = model
        self._keys = parse_api_keys(api_key) if isinstance(api_key, str) else list(api_key)
        self._genai = genai
        self._lock = threading.Lock()
        self._key_idx = 0
        self._last_usage: TokenUsage | None = None

    def _next_key(self) -> str:
        with self._lock:
            key = self._keys[self._key_idx % len(self._keys)]
            self._key_idx += 1
            return key

    def call(self, prompt: str, schema: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        self._last_usage = None
        last_exc: Exception | None = None
        for _ in range(len(self._keys)):
            key = self._next_key()
            try:
                with self._lock:
                    self._genai.configure(api_key=key)
                    gen_model = self._genai.GenerativeModel(self.model)
                response = gen_model.generate_content(
                    prompt,
                    generation_config={"response_mime_type": "application/json"},
                    request_options={"timeout": timeout},
                )
                meta = getattr(response, "usage_metadata", None)
                if meta:
                    in_tok = int(getattr(meta, "prompt_token_count", 0))
                    out_tok = int(getattr(meta, "candidates_token_count", 0))
                    tot_tok = int(getattr(meta, "total_token_count", in_tok + out_tok))
                    self._last_usage = TokenUsage(input=in_tok, output=out_tok, total=tot_tok)
                return json.loads(response.text or "{}")
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON from LLM: {exc}") from exc
            except Exception as exc:
                last_exc = exc
                msg = str(exc).lower()
                if "429" in msg or "resource_exhausted" in msg or "quota" in msg or "rate" in msg:
                    continue
                if "timeout" in msg or "deadline" in msg:
                    raise TimeoutError(f"LLM call timed out after {timeout}s") from exc
                raise APIError(str(exc)) from exc
        raise APIError(str(last_exc or "All Google API keys exhausted"))

    def usage(self) -> TokenUsage | None:
        return self._last_usage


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
) -> dict[str, Any]:
    """Invoke LLMProvider with retry-on-error and CallBudget tracking."""
    budget.check_or_raise()

    start = time.time()
    attempts = 0
    current_prompt = prompt

    while attempts <= max_retries:
        try:
            result = provider.call(current_prompt, schema, timeout=30.0)
            validate_llm_response(result)

            budget.calls += 1
            budget.elapsed += time.time() - start
            usage = provider.usage()
            if usage is not None:
                budget.tokens_in += usage.input
                budget.tokens_out += usage.output
            return result
        except (TimeoutError, ValueError, APIError) as exc:
            attempts += 1
            if attempts <= max_retries:
                current_prompt = f"{prompt}\n\n[Previous attempt failed: {exc}. Please try again.]"
            else:
                budget.calls += attempts
                budget.elapsed += time.time() - start
                raise
    raise APIError("Unreachable retry loop exit")
