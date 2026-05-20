"""
core/llm_router.py — Routes agents to optimal LLM models.

Strategy:
  - Each agent has a PRIMARY model and FALLBACK chain
  - If primary fails → try fallback → try fallback → error
  - Tracks cost and usage per agent per run
  - Supports runtime model override via API
"""

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.llm_providers import (
    AnthropicProvider, GeminiProvider,
    OllamaProvider, OpenAIProvider,
    BaseLLMProvider, LLMResponse,
)
from core.config import settings

logger = logging.getLogger(__name__)


# ── Routing config ────────────────────────────────────────────────────────────

@dataclass
class ModelConfig:
    """Model assignment for one agent."""
    provider: str               # "anthropic" | "openai" | "gemini" | "ollama"
    model: str                  # exact model name
    fallbacks: List[Dict] = field(default_factory=list)  # [{provider, model}]
    max_tokens: int = 4096
    temperature_note: str = ""  # for documentation


# Default routing table — one entry per agent
DEFAULT_ROUTING: Dict[str, ModelConfig] = {
    "RequirementsAgent": ModelConfig(
        provider="anthropic",
        model="claude-haiku-4-5-20251001",
        fallbacks=[
            {"provider": "openai",    "model": "gpt-4o-mini"},
            {"provider": "anthropic", "model": "claude-sonnet-4-20250514"},
        ],
        temperature_note="Fast model for structured extraction",
    ),
    "SystemDesignAgent": ModelConfig(
        provider="anthropic",
        model="claude-sonnet-4-20250514",
        fallbacks=[
            {"provider": "openai",  "model": "gpt-4o"},
            {"provider": "gemini",  "model": "gemini-1.5-pro"},
        ],
        temperature_note="Strong model for architecture decisions",
    ),
    "TaskPlanningAgent": ModelConfig(
        provider="anthropic",
        model="claude-haiku-4-5-20251001",
        fallbacks=[
            {"provider": "openai", "model": "gpt-4o-mini"},
        ],
        temperature_note="Fast model for task breakdown",
    ),
    "CodeGenerationAgent": ModelConfig(
        provider="anthropic",
        model="claude-sonnet-4-20250514",
        fallbacks=[
            {"provider": "openai",  "model": "gpt-4o"},
            {"provider": "ollama",  "model": "codellama"},
        ],
        max_tokens=8192,
        temperature_note="Best model for code generation",
    ),
    "CodeReviewAgent": ModelConfig(
        provider="anthropic",
        model="claude-sonnet-4-20250514",
        fallbacks=[
            {"provider": "openai", "model": "gpt-4o"},
        ],
        temperature_note="Strong model for deep code analysis",
    ),
    "TestingAgent": ModelConfig(
        provider="anthropic",
        model="claude-haiku-4-5-20251001",
        fallbacks=[
            {"provider": "openai",  "model": "gpt-4o-mini"},
            {"provider": "ollama",  "model": "codellama"},
        ],
        temperature_note="Fast model for test generation",
    ),
    "DeploymentAgent": ModelConfig(
        provider="anthropic",
        model="claude-haiku-4-5-20251001",
        fallbacks=[
            {"provider": "openai", "model": "gpt-4o-mini"},
        ],
        temperature_note="Fast model for deployment config",
    ),
    "MonitoringAgent": ModelConfig(
        provider="anthropic",
        model="claude-haiku-4-5-20251001",
        fallbacks=[
            {"provider": "openai", "model": "gpt-4o-mini"},
        ],
        temperature_note="Fast model for monitoring strategy",
    ),
}


class LLMRouter:
    """
    Routes agent requests to appropriate LLM providers.
    Handles fallback chains and tracks usage + cost.
    """

    def __init__(self):
        self._providers: Dict[str, BaseLLMProvider] = {}
        self._routing = dict(DEFAULT_ROUTING)
        self._overrides: Dict[str, ModelConfig] = {}  # runtime overrides
        self._usage_stats: Dict[str, Dict] = {}        # per-agent stats
        self._total_cost: float = 0.0
        self._initialized = False

    def initialize(self) -> None:
        """Set up providers from config."""
        if settings.ANTHROPIC_API_KEY:
            self._providers["anthropic"] = AnthropicProvider(settings.ANTHROPIC_API_KEY)
            logger.info("✅ Anthropic provider ready")

        if settings.OPENAI_API_KEY:
            self._providers["openai"] = OpenAIProvider(settings.OPENAI_API_KEY)
            logger.info("✅ OpenAI provider ready")

        if settings.GEMINI_API_KEY:
            self._providers["gemini"] = GeminiProvider(settings.GEMINI_API_KEY)
            logger.info("✅ Gemini provider ready")

        if settings.OLLAMA_BASE_URL:
            self._providers["ollama"] = OllamaProvider(settings.OLLAMA_BASE_URL)
            logger.info("✅ Ollama provider ready")

        self._initialized = True
        logger.info(
            f"🤖 LLM Router initialized with {len(self._providers)} providers"
        )

    async def complete(
        self,
        agent_name: str,
        messages: List[Dict],
        system: str,
        max_tokens: Optional[int] = None,
    ) -> LLMResponse:
        """
        Route a completion request to the best available model.
        Tries fallbacks automatically on failure.
        """
        if not self._initialized:
            self.initialize()

        # Get routing config (check runtime overrides first)
        config = self._overrides.get(agent_name) or self._routing.get(agent_name)
        if not config:
            # Default fallback
            config = ModelConfig(
                provider="anthropic",
                model="claude-sonnet-4-20250514",
            )

        # Build attempt chain: primary + fallbacks
        attempts = [
            {"provider": config.provider, "model": config.model}
        ] + config.fallbacks

        last_error = None
        for attempt in attempts:
            provider_name = attempt["provider"]
            model = attempt["model"]
            provider = self._providers.get(provider_name)

            if not provider:
                logger.warning(
                    f"Provider '{provider_name}' not configured — skipping"
                )
                continue

            try:
                logger.info(
                    f"🤖 [{agent_name}] → {provider_name}/{model}"
                )
                response = await provider.complete(
                    messages=messages,
                    system=system,
                    model=model,
                    max_tokens=max_tokens or config.max_tokens,
                )

                # Track usage
                self._track_usage(agent_name, response)
                return response

            except Exception as e:
                last_error = e
                logger.warning(
                    f"⚠️ [{agent_name}] {provider_name}/{model} failed: {e} "
                    f"— trying fallback"
                )
                continue

        raise RuntimeError(
            f"All LLM providers failed for {agent_name}. "
            f"Last error: {last_error}"
        )

    def _track_usage(self, agent_name: str, response: LLMResponse) -> None:
        """Record token usage and cost."""
        if agent_name not in self._usage_stats:
            self._usage_stats[agent_name] = {
                "calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
                "models_used": [],
            }

        stats = self._usage_stats[agent_name]
        stats["calls"] += 1
        stats["input_tokens"]  += response.input_tokens
        stats["output_tokens"] += response.output_tokens
        stats["cost_usd"]      += response.cost_usd
        stats["models_used"].append(f"{response.provider}/{response.model}")

        self._total_cost += response.cost_usd

        logger.info(
            f"💰 [{agent_name}] {response.provider}/{response.model} "
            f"— in={response.input_tokens} out={response.output_tokens} "
            f"cost=${response.cost_usd:.4f} "
            f"(total=${self._total_cost:.4f})"
        )

    # ── Runtime overrides ─────────────────────────────────────────────────────

    def set_override(
        self,
        agent_name: str,
        provider: str,
        model: str,
        fallbacks: Optional[List[Dict]] = None,
    ) -> None:
        """Override routing for a specific agent at runtime."""
        self._overrides[agent_name] = ModelConfig(
            provider=provider,
            model=model,
            fallbacks=fallbacks or [],
        )
        logger.info(f"🔄 Override set: {agent_name} → {provider}/{model}")

    def clear_override(self, agent_name: str) -> None:
        self._overrides.pop(agent_name, None)

    def clear_all_overrides(self) -> None:
        self._overrides.clear()

    # ── Stats & info ──────────────────────────────────────────────────────────

    def get_routing_table(self) -> Dict[str, Any]:
        """Return current routing configuration."""
        table = {}
        for agent, config in self._routing.items():
            override = self._overrides.get(agent)
            table[agent] = {
                "primary": {
                    "provider": override.provider if override else config.provider,
                    "model":    override.model    if override else config.model,
                },
                "fallbacks": override.fallbacks if override else config.fallbacks,
                "overridden": agent in self._overrides,
                "note": config.temperature_note,
            }
        return table

    def get_usage_stats(self) -> Dict[str, Any]:
        return {
            "per_agent": self._usage_stats,
            "total_cost_usd": round(self._total_cost, 4),
            "total_calls": sum(
                s["calls"] for s in self._usage_stats.values()
            ),
            "total_tokens": sum(
                s["input_tokens"] + s["output_tokens"]
                for s in self._usage_stats.values()
            ),
        }

    def get_available_providers(self) -> Dict[str, List[str]]:
        return {
            name: provider.available_models
            for name, provider in self._providers.items()
        }

    def reset_stats(self) -> None:
        self._usage_stats.clear()
        self._total_cost = 0.0


# ── Shared instance ───────────────────────────────────────────────────────────
llm_router = LLMRouter()