"""
core/base_agent.py — Abstract base class for all SDLC agents.

Now includes:
  - Circuit breaker per LLM provider
  - Exponential backoff retry
  - Token budget enforcement
  - Dead letter queue on permanent failure
  - Memory recall
  - Self-correction feedback injection
"""

import asyncio
import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.message_bus import Message, MessageBus
from core.llm_router import llm_router
from core.circuit_breaker import circuit_registry, CircuitOpenError
from core.retry_policy import llm_retry_policy
from core.token_budget import budget_manager, BudgetExceededError
from core.dead_letter_queue import dead_letter_queue

logger = logging.getLogger(__name__)


@dataclass
class AgentContext:
    agent_name:           str
    conversation_history: List[Dict] = field(default_factory=list)
    artifacts:            Dict[str, Any] = field(default_factory=dict)
    iteration:            int   = 0
    retry_count:          int   = 0
    total_cost:           float = 0.0

    def add_turn(self, role: str, content: str):
        self.conversation_history.append({"role": role, "content": content})

    def clear_history(self):
        self.conversation_history.clear()
        self.iteration = 0

    def reset_for_retry(self):
        self.conversation_history.clear()
        self.iteration  = 0
        self.retry_count += 1


class BaseAgent(ABC):

    def __init__(self, bus: MessageBus):
        self.bus     = bus
        self.context = AgentContext(agent_name=self.name)
        self._register()

    # ── Identity ──────────────────────────────────────────────────────────────

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def role(self) -> str: ...

    @property
    @abstractmethod
    def subscribed_topics(self) -> List[str]: ...

    @property
    @abstractmethod
    def output_topic(self) -> str: ...

    @property
    @abstractmethod
    def system_prompt(self) -> str: ...

    # ── Registration ──────────────────────────────────────────────────────────

    def _register(self):
        for topic in self.subscribed_topics:
            self.bus.subscribe(topic, self._handle)
        logger.info(f"🤖 Agent '{self.name}' registered on: {self.subscribed_topics}")

    # ── Message handling ──────────────────────────────────────────────────────

    def _handle(self, message: Message):
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._async_handle(message))
        except RuntimeError:
            asyncio.run(self._async_handle(message))

    async def _async_handle(self, message: Message):
        logger.info(f"⚙️  [{self.name}] processing from '{message.sender}'")

        retry_attempt = message.payload.get("retry_attempt", 0)
        run_id        = message.payload.get("run_id", "unknown")

        if retry_attempt > 0:
            self.context.reset_for_retry()

        try:
            # ── Budget check ──────────────────────────────────────────────────
            try:
                budget_manager.check_budget(run_id)
            except BudgetExceededError as e:
                logger.error(f"💰 [{self.name}] Budget exceeded: {e}")
                await self.bus.publish(Message(
                    topic="agent.budget_exceeded",
                    sender=self.name,
                    payload={"error": str(e), "run_id": run_id},
                ))
                return

            # ── Build prompt ──────────────────────────────────────────────────
            user_prompt = self.build_prompt(message)

            # ── Inject correction feedback ────────────────────────────────────
            correction = message.payload.get("correction_feedback")
            if correction:
                user_prompt = (
                    f"{correction}\n\n{'='*60}\n"
                    f"Fix ALL issues above in your response.\n"
                    f"{'='*60}\n\n{user_prompt}"
                )

            # ── Inject memory context ─────────────────────────────────────────
            try:
                from core.memory_manager import MemoryManager
                project_name   = message.payload.get("project_name")
                memory_context = await MemoryManager.recall(
                    agent_name=self.name,
                    query=user_prompt[:200],
                    project_name=project_name,
                    top_k=3,
                )
                if memory_context:
                    memory_str = MemoryManager.format_for_prompt(memory_context)
                    if memory_str:
                        user_prompt = memory_str + "\n\n" + user_prompt
            except Exception as mem_err:
                logger.debug(f"Memory recall skipped: {mem_err}")

            # ── Call LLM (with circuit breaker + retry) ───────────────────────
            response_text = await self._call_llm_with_resilience(
                user_prompt=user_prompt,
                run_id=run_id,
            )

            # ── Parse and publish result ──────────────────────────────────────
            result_payload = self.parse_response(response_text, message)
            result_payload["retry_attempt"] = retry_attempt
            if correction:
                result_payload["had_correction"] = True

            await self.bus.publish(Message(
                topic=self.output_topic,
                sender=self.name,
                payload=result_payload,
                reply_to=message.message_id,
            ))
            logger.info(f"✅ [{self.name}] published to '{self.output_topic}'")

        except BudgetExceededError:
            pass  # already handled above

        except Exception as e:
            logger.error(f"❌ [{self.name}] failed permanently: {e}", exc_info=True)

            # Push to DLQ
            await dead_letter_queue.push(
                run_id=run_id,
                agent_name=self.name,
                topic=message.topic,
                payload=message.payload,
                error=str(e),
                retry_count=retry_attempt,
                context={"message_id": message.message_id},
            )

            await self.bus.publish(Message(
                topic="agent.error",
                sender=self.name,
                payload={
                    "error":        str(e),
                    "source_topic": message.topic,
                    "run_id":       run_id,
                    "dlq":          True,
                },
            ))

    # ── LLM call with resilience ──────────────────────────────────────────────

    async def _call_llm_with_resilience(
        self,
        user_prompt: str,
        run_id:      str,
    ) -> str:
        """
        Call LLM through:
          1. Circuit breaker (per provider)
          2. Retry with exponential backoff
          3. Budget tracking
        """
        self.context.add_turn("user", user_prompt)
        self.context.iteration += 1

        async def _do_call():
            # Get routing config to find provider
            from core.llm_router import llm_router
            config = llm_router._overrides.get(self.name) or \
                     llm_router._routing.get(self.name)
            provider_name = config.provider if config else "anthropic"

            # Get circuit breaker for this provider
            cb = circuit_registry.get(provider_name)

            async def _api_call():
                budget_manager.check_budget(run_id)  # re-check inside retry loop
                return await llm_router.complete(
                    agent_name=self.name,
                    messages=self.context.conversation_history,
                    system=self.system_prompt,
                )

            # Execute through circuit breaker
            try:
                response = await cb.call(_api_call)
            except CircuitOpenError as e:
                # Try fallback providers
                logger.warning(f"Circuit open for {provider_name} — trying fallbacks")
                response = await llm_router.complete(
                    agent_name=self.name,
                    messages=self.context.conversation_history,
                    system=self.system_prompt,
                )

            return response

        # Execute with retry policy
        response = await llm_retry_policy.execute(
            fn=_do_call,
            label=f"{self.name} LLM call",
        )

        # Record cost
        cost = response.cost_usd
        self.context.total_cost += cost
        budget_manager.record_spend(run_id, cost, self.name)

        self.context.add_turn("assistant", response.text)
        return response.text

    # ── Subclass hooks ────────────────────────────────────────────────────────

    @abstractmethod
    def build_prompt(self, message: Message) -> str: ...

    def parse_response(
        self, response_text: str, original_message: Message
    ) -> Dict[str, Any]:
        return {
            "raw":          response_text,
            "agent":        self.name,
            "source_topic": original_message.topic,
        }

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _extract_json(self, text: str) -> Optional[Dict]:
        import re
        pattern = r"```(?:json)?\s*(\{[\s\S]*?\})\s*```"
        match = re.search(pattern, text)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                pass
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return None

    def _extract_code_block(self, text: str, lang: str = "") -> str:
        import re
        pattern = rf"```{lang}\s*([\s\S]*?)\s*```"
        match = re.search(pattern, text)
        return match.group(1).strip() if match else text.strip()

    def __repr__(self):
        return f"<Agent name={self.name!r} role={self.role!r}>"