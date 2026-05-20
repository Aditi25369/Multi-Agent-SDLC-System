"""
core/llm_providers.py — LLM provider implementations.

Supports:
  - Anthropic Claude (all models)
  - OpenAI GPT-4o / GPT-4o-mini
  - Google Gemini
  - Ollama (local models)

Each provider implements the same interface:
  async def complete(messages, system, max_tokens) -> str
"""

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)


# ── Provider base ─────────────────────────────────────────────────────────────

@dataclass
class LLMResponse:
    text: str
    model: str
    provider: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class BaseLLMProvider(ABC):
    """Abstract base for all LLM providers."""

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def available_models(self) -> List[str]: ...

    @abstractmethod
    async def complete(
        self,
        messages: List[Dict],
        system: str,
        model: str,
        max_tokens: int = 4096,
    ) -> LLMResponse: ...

    async def is_available(self) -> bool:
        """Check if this provider is reachable."""
        try:
            await self.complete(
                messages=[{"role": "user", "content": "ping"}],
                system="Reply with: pong",
                model=self.available_models[0],
                max_tokens=10,
            )
            return True
        except Exception:
            return False


# ── Anthropic ─────────────────────────────────────────────────────────────────

# Cost per 1M tokens (USD)
ANTHROPIC_COSTS = {
    "claude-haiku-4-5-20251001":     {"input": 0.80,  "output": 4.00},
    "claude-sonnet-4-20250514": {"input": 3.00,  "output": 15.00},
    "claude-opus-4-20250514":   {"input": 15.00, "output": 75.00},
}


class AnthropicProvider(BaseLLMProvider):

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = "https://api.anthropic.com/v1/messages"

    @property
    def name(self) -> str:
        return "anthropic"

    @property
    def available_models(self) -> List[str]:
        return [
            "claude-sonnet-4-20250514",
            "claude-haiku-4-5-20251001",
            "claude-opus-4-20250514",
        ]

    async def complete(
        self,
        messages: List[Dict],
        system: str,
        model: str,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                self.base_url,
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                },
                json={
                    "model": model,
                    "max_tokens": max_tokens,
                    "system": system,
                    "messages": messages,
                },
            )
            resp.raise_for_status()
            data = resp.json()

        text = "".join(
            b["text"] for b in data.get("content", [])
            if b.get("type") == "text"
        )
        usage = data.get("usage", {})
        input_tokens  = usage.get("input_tokens", 0)
        output_tokens = usage.get("output_tokens", 0)

        # Calculate cost
        costs = ANTHROPIC_COSTS.get(model, {"input": 3.0, "output": 15.0})
        cost = (
            input_tokens  / 1_000_000 * costs["input"] +
            output_tokens / 1_000_000 * costs["output"]
        )

        return LLMResponse(
            text=text,
            model=model,
            provider="anthropic",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=round(cost, 6),
        )


# ── OpenAI ────────────────────────────────────────────────────────────────────

OPENAI_COSTS = {
    "gpt-4o":               {"input": 5.00,  "output": 15.00},
    "gpt-4o-mini":          {"input": 0.15,  "output": 0.60},
    "gpt-4-turbo":          {"input": 10.00, "output": 30.00},
}


class OpenAIProvider(BaseLLMProvider):

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = "https://api.openai.com/v1/chat/completions"

    @property
    def name(self) -> str:
        return "openai"

    @property
    def available_models(self) -> List[str]:
        return ["gpt-4o", "gpt-4o-mini", "gpt-4-turbo"]

    async def complete(
        self,
        messages: List[Dict],
        system: str,
        model: str,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        # OpenAI uses system as first message
        openai_messages = [{"role": "system", "content": system}] + messages

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                self.base_url,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "max_tokens": max_tokens,
                    "messages": openai_messages,
                },
            )
            resp.raise_for_status()
            data = resp.json()

        text = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        input_tokens  = usage.get("prompt_tokens", 0)
        output_tokens = usage.get("completion_tokens", 0)

        costs = OPENAI_COSTS.get(model, {"input": 5.0, "output": 15.0})
        cost = (
            input_tokens  / 1_000_000 * costs["input"] +
            output_tokens / 1_000_000 * costs["output"]
        )

        return LLMResponse(
            text=text,
            model=model,
            provider="openai",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=round(cost, 6),
        )


# ── Google Gemini ─────────────────────────────────────────────────────────────

GEMINI_COSTS = {
    "gemini-1.5-pro":   {"input": 3.50,  "output": 10.50},
    "gemini-1.5-flash": {"input": 0.075, "output": 0.30},
    "gemini-2.0-flash": {"input": 0.10,  "output": 0.40},
}


class GeminiProvider(BaseLLMProvider):

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.base_url = "https://generativelanguage.googleapis.com/v1beta"

    @property
    def name(self) -> str:
        return "gemini"

    @property
    def available_models(self) -> List[str]:
        return ["gemini-2.0-flash", "gemini-1.5-pro", "gemini-1.5-flash"]

    async def complete(
        self,
        messages: List[Dict],
        system: str,
        model: str,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        # Convert to Gemini format
        gemini_contents = []
        for msg in messages:
            role = "user" if msg["role"] == "user" else "model"
            gemini_contents.append({
                "role": role,
                "parts": [{"text": msg["content"]}],
            })

        url = f"{self.base_url}/models/{model}:generateContent?key={self.api_key}"

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                url,
                json={
                    "system_instruction": {"parts": [{"text": system}]},
                    "contents": gemini_contents,
                    "generationConfig": {"maxOutputTokens": max_tokens},
                },
            )
            resp.raise_for_status()
            data = resp.json()

        text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata", {})
        input_tokens  = usage.get("promptTokenCount", 0)
        output_tokens = usage.get("candidatesTokenCount", 0)

        costs = GEMINI_COSTS.get(model, {"input": 3.5, "output": 10.5})
        cost = (
            input_tokens  / 1_000_000 * costs["input"] +
            output_tokens / 1_000_000 * costs["output"]
        )

        return LLMResponse(
            text=text,
            model=model,
            provider="gemini",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=round(cost, 6),
        )


# ── Ollama (local) ────────────────────────────────────────────────────────────

class OllamaProvider(BaseLLMProvider):
    """Ollama local model runner — free, no API key needed."""

    def __init__(self, base_url: str = "http://localhost:11434"):
        self.base_url = base_url.rstrip("/")

    @property
    def name(self) -> str:
        return "ollama"

    @property
    def available_models(self) -> List[str]:
        return ["llama3", "mistral", "codellama", "deepseek-coder"]

    async def complete(
        self,
        messages: List[Dict],
        system: str,
        model: str,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        # Combine system + messages for Ollama
        ollama_messages = [{"role": "system", "content": system}] + messages

        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": model,
                    "messages": ollama_messages,
                    "stream": False,
                    "options": {"num_predict": max_tokens},
                },
            )
            resp.raise_for_status()
            data = resp.json()

        text = data["message"]["content"]

        return LLMResponse(
            text=text,
            model=model,
            provider="ollama",
            input_tokens=0,
            output_tokens=0,
            cost_usd=0.0,  # local = free!
        )