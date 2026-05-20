"""
core/retry_policy.py — Exponential Backoff Retry Policy

Wraps async functions with configurable retry logic:
  - Exponential backoff with jitter
  - Per-exception-type retry decisions
  - Max attempts configurable per call type
  - Integrates with circuit breaker

Usage:
    result = await retry_policy.execute(
        fn=my_async_function,
        args=(arg1, arg2),
        max_attempts=3,
        label="Claude API call",
    )
"""

import asyncio
import logging
import random
import time
from typing import Any, Callable, Optional, Tuple, Type

logger = logging.getLogger(__name__)


class RetryPolicy:
    """
    Exponential backoff with jitter for async functions.

    Backoff formula:
        wait = min(base * 2^attempt + jitter, max_wait)
    """

    def __init__(
        self,
        base_delay:    float = 1.0,
        max_delay:     float = 60.0,
        multiplier:    float = 2.0,
        jitter:        float = 0.5,
        max_attempts:  int   = 3,
    ):
        self.base_delay   = base_delay
        self.max_delay    = max_delay
        self.multiplier   = multiplier
        self.jitter       = jitter
        self.max_attempts = max_attempts

    def _wait_time(self, attempt: int) -> float:
        """Calculate wait time for attempt N (0-indexed)."""
        delay = min(
            self.base_delay * (self.multiplier ** attempt),
            self.max_delay,
        )
        # Add random jitter to prevent thundering herd
        jitter = random.uniform(0, self.jitter * delay)
        return delay + jitter

    def _should_retry(self, exc: Exception) -> bool:
        """
        Decide if an exception is retryable.
        Don't retry on auth errors, budget exceeded, or circuit open.
        """
        from core.circuit_breaker import CircuitOpenError
        from core.token_budget import BudgetExceededError

        # Never retry these
        non_retryable = (
            CircuitOpenError,
            BudgetExceededError,
            KeyboardInterrupt,
            SystemExit,
        )
        if isinstance(exc, non_retryable):
            return False

        # Retry on HTTP errors (except auth)
        import httpx
        if isinstance(exc, httpx.HTTPStatusError):
            # Don't retry 4xx except 429 (rate limit)
            if exc.response.status_code == 429:
                return True
            if 400 <= exc.response.status_code < 500:
                return False

        # Retry on network errors
        if isinstance(exc, (httpx.ConnectError, httpx.TimeoutException,
                             httpx.RemoteProtocolError)):
            return True

        # Retry on general exceptions
        return True

    async def execute(
        self,
        fn:           Callable,
        args:         tuple = (),
        kwargs:       dict  = None,
        max_attempts: Optional[int] = None,
        label:        str = "operation",
        on_retry:     Optional[Callable] = None,
    ) -> Any:
        """
        Execute fn with retry logic.

        Args:
            fn:           Async function to call
            args:         Positional args for fn
            kwargs:       Keyword args for fn
            max_attempts: Override default max_attempts
            label:        Human-readable label for logging
            on_retry:     Optional callback(attempt, error, wait) on each retry
        """
        kwargs    = kwargs or {}
        attempts  = max_attempts or self.max_attempts
        last_error = None

        for attempt in range(attempts):
            try:
                result = await fn(*args, **kwargs)
                if attempt > 0:
                    logger.info(f"✅ [{label}] succeeded on attempt {attempt + 1}")
                return result

            except Exception as exc:
                last_error = exc

                # Check if retryable
                if not self._should_retry(exc):
                    logger.warning(
                        f"❌ [{label}] non-retryable error: {type(exc).__name__}: {exc}"
                    )
                    raise

                # Last attempt
                if attempt == attempts - 1:
                    logger.error(
                        f"❌ [{label}] failed after {attempts} attempts. "
                        f"Last error: {exc}"
                    )
                    raise

                # Calculate wait
                wait = self._wait_time(attempt)
                logger.warning(
                    f"⚠️  [{label}] attempt {attempt + 1}/{attempts} failed: "
                    f"{type(exc).__name__}: {str(exc)[:100]}. "
                    f"Retrying in {wait:.1f}s…"
                )

                if on_retry:
                    try:
                        await on_retry(attempt + 1, exc, wait)
                    except Exception:
                        pass

                await asyncio.sleep(wait)

        raise last_error


# ── Preset policies ───────────────────────────────────────────────────────────

# For LLM API calls (patient, allows long waits)
llm_retry_policy = RetryPolicy(
    base_delay=2.0,
    max_delay=120.0,
    multiplier=2.0,
    jitter=1.0,
    max_attempts=3,
)

# For DB operations (fast retry)
db_retry_policy = RetryPolicy(
    base_delay=0.5,
    max_delay=10.0,
    multiplier=2.0,
    jitter=0.2,
    max_attempts=3,
)

# For health checks (quick)
health_retry_policy = RetryPolicy(
    base_delay=0.1,
    max_delay=2.0,
    multiplier=2.0,
    jitter=0.1,
    max_attempts=2,
)