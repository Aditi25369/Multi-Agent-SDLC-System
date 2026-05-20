"""
core/circuit_breaker.py — Circuit Breaker for LLM API calls

States:
  CLOSED   → normal operation, requests pass through
  OPEN     → too many failures, requests blocked immediately
  HALF_OPEN→ testing if service recovered (one request allowed)

Thresholds:
  - Opens after 5 consecutive failures
  - Waits 60 seconds before trying HALF_OPEN
  - Closes after 2 consecutive successes in HALF_OPEN

Per-provider circuit breakers so one bad LLM
doesn't block all agents.
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


class CircuitState(Enum):
    CLOSED    = "closed"     # healthy — requests flow normally
    OPEN      = "open"       # broken — requests blocked
    HALF_OPEN = "half_open"  # recovering — one test request allowed


@dataclass
class CircuitStats:
    failures:          int   = 0
    successes:         int   = 0
    consecutive_fails: int   = 0
    consecutive_wins:  int   = 0
    last_failure_time: float = 0.0
    total_requests:    int   = 0
    total_blocked:     int   = 0


class CircuitBreaker:
    """
    Per-service circuit breaker.

    Usage:
        cb = CircuitBreaker(name="anthropic", failure_threshold=5)

        try:
            result = await cb.call(my_async_fn, arg1, arg2)
        except CircuitOpenError:
            # service is down, use fallback
    """

    def __init__(
        self,
        name:              str,
        failure_threshold: int   = 5,
        success_threshold: int   = 2,
        timeout_seconds:   float = 60.0,
        half_open_max:     int   = 1,
    ):
        self.name              = name
        self.failure_threshold = failure_threshold
        self.success_threshold = success_threshold
        self.timeout_seconds   = timeout_seconds
        self.half_open_max     = half_open_max

        self._state            = CircuitState.CLOSED
        self._stats            = CircuitStats()
        self._half_open_calls  = 0
        self._lock             = asyncio.Lock()

    @property
    def state(self) -> CircuitState:
        return self._state

    @property
    def is_open(self) -> bool:
        return self._state == CircuitState.OPEN

    async def call(self, fn: Callable, *args, **kwargs) -> Any:
        """
        Execute fn through the circuit breaker.
        Raises CircuitOpenError if circuit is OPEN.
        """
        async with self._lock:
            await self._evaluate_state()

            if self._state == CircuitState.OPEN:
                self._stats.total_blocked += 1
                raise CircuitOpenError(
                    f"Circuit '{self.name}' is OPEN. "
                    f"Service unavailable. "
                    f"Retry after {self._seconds_until_retry():.0f}s"
                )

            if self._state == CircuitState.HALF_OPEN:
                if self._half_open_calls >= self.half_open_max:
                    self._stats.total_blocked += 1
                    raise CircuitOpenError(
                        f"Circuit '{self.name}' is HALF_OPEN — "
                        f"test call already in progress"
                    )
                self._half_open_calls += 1

        self._stats.total_requests += 1

        try:
            result = await fn(*args, **kwargs)
            await self._on_success()
            return result
        except CircuitOpenError:
            raise
        except Exception as e:
            await self._on_failure(e)
            raise

    async def _evaluate_state(self) -> None:
        """Check if OPEN circuit should transition to HALF_OPEN."""
        if self._state == CircuitState.OPEN:
            elapsed = time.time() - self._stats.last_failure_time
            if elapsed >= self.timeout_seconds:
                self._state           = CircuitState.HALF_OPEN
                self._half_open_calls = 0
                logger.info(
                    f"🔶 Circuit '{self.name}': OPEN → HALF_OPEN "
                    f"(testing recovery)"
                )

    async def _on_success(self) -> None:
        async with self._lock:
            self._stats.successes         += 1
            self._stats.consecutive_fails  = 0
            self._stats.consecutive_wins  += 1

            if self._state == CircuitState.HALF_OPEN:
                if self._stats.consecutive_wins >= self.success_threshold:
                    self._state = CircuitState.CLOSED
                    self._stats.consecutive_wins = 0
                    logger.info(
                        f"✅ Circuit '{self.name}': HALF_OPEN → CLOSED "
                        f"(service recovered)"
                    )

    async def _on_failure(self, error: Exception) -> None:
        async with self._lock:
            self._stats.failures           += 1
            self._stats.consecutive_fails  += 1
            self._stats.consecutive_wins    = 0
            self._stats.last_failure_time   = time.time()

            if self._state == CircuitState.HALF_OPEN:
                # Test failed — go back to OPEN
                self._state = CircuitState.OPEN
                logger.warning(
                    f"🔴 Circuit '{self.name}': HALF_OPEN → OPEN "
                    f"(recovery test failed: {error})"
                )
            elif (
                self._state == CircuitState.CLOSED
                and self._stats.consecutive_fails >= self.failure_threshold
            ):
                self._state = CircuitState.OPEN
                logger.error(
                    f"🔴 Circuit '{self.name}': CLOSED → OPEN "
                    f"({self._stats.consecutive_fails} consecutive failures)"
                )

    def _seconds_until_retry(self) -> float:
        elapsed = time.time() - self._stats.last_failure_time
        return max(0, self.timeout_seconds - elapsed)

    def get_stats(self) -> Dict:
        return {
            "name":              self.name,
            "state":             self._state.value,
            "failures":          self._stats.failures,
            "successes":         self._stats.successes,
            "consecutive_fails": self._stats.consecutive_fails,
            "total_requests":    self._stats.total_requests,
            "total_blocked":     self._stats.total_blocked,
            "seconds_until_retry": self._seconds_until_retry() if self.is_open else 0,
        }

    def reset(self) -> None:
        """Manually reset circuit to CLOSED (admin action)."""
        self._state  = CircuitState.CLOSED
        self._stats  = CircuitStats()
        logger.info(f"⚡ Circuit '{self.name}' manually reset to CLOSED")


class CircuitOpenError(Exception):
    """Raised when a circuit breaker is OPEN."""
    pass


# ── Circuit Breaker Registry ──────────────────────────────────────────────────

class CircuitBreakerRegistry:
    """
    Manages one circuit breaker per LLM provider.
    Agents call registry.get("anthropic") to get the breaker.
    """

    def __init__(self):
        self._breakers: Dict[str, CircuitBreaker] = {}

    def get(self, name: str) -> CircuitBreaker:
        if name not in self._breakers:
            self._breakers[name] = CircuitBreaker(
                name=name,
                failure_threshold=5,
                success_threshold=2,
                timeout_seconds=60.0,
            )
        return self._breakers[name]

    def get_all_stats(self) -> Dict[str, Dict]:
        return {name: cb.get_stats() for name, cb in self._breakers.items()}

    def reset(self, name: str) -> None:
        if name in self._breakers:
            self._breakers[name].reset()

    def reset_all(self) -> None:
        for cb in self._breakers.values():
            cb.reset()


# Shared instance
circuit_registry = CircuitBreakerRegistry()