"""
core/rate_limiter.py — Per-user rate limiting via Redis

Limits:
  - viewer:   10 requests/minute
  - operator: 60 requests/minute
  - admin:    unlimited

Uses Redis sliding window counter.
Falls back to in-memory if Redis unavailable.
"""

import logging
import time
from collections import defaultdict
from typing import Dict, Optional

from fastapi import HTTPException, Request, status
from db.models import UserRole

logger = logging.getLogger(__name__)

# ── Rate limits per role (requests per minute) ────────────────────────────────

RATE_LIMITS: Dict[UserRole, int] = {
    UserRole.VIEWER:   10,
    UserRole.OPERATOR: 60,
    UserRole.ADMIN:    0,   # 0 = unlimited
}

WINDOW_SECONDS = 60


class RateLimiter:
    """
    Sliding window rate limiter.
    Uses Redis when available, falls back to in-memory dict.
    """

    def __init__(self):
        self._redis = None
        self._memory: Dict[str, list] = defaultdict(list)  # fallback

    async def init_redis(self, redis_url: str) -> None:
        try:
            import redis.asyncio as aioredis
            self._redis = await aioredis.from_url(redis_url, decode_responses=True)
            logger.info("✅ RateLimiter connected to Redis")
        except Exception as e:
            logger.warning(f"RateLimiter Redis unavailable: {e} — using memory fallback")

    async def check(
        self,
        user_id: str,
        role: UserRole,
        request: Optional[Request] = None,
    ) -> None:
        """
        Check rate limit for a user.
        Raises HTTP 429 if exceeded.
        """
        limit = RATE_LIMITS.get(role, 30)
        if limit == 0:
            return  # unlimited

        key = f"rate:{user_id}"
        now = time.time()

        if self._redis:
            await self._check_redis(key, limit, now)
        else:
            self._check_memory(key, limit, now)

    async def _check_redis(self, key: str, limit: int, now: float) -> None:
        try:
            pipe = self._redis.pipeline()
            window_start = now - WINDOW_SECONDS

            # Remove old entries
            await pipe.zremrangebyscore(key, 0, window_start)
            # Count current window
            await pipe.zcard(key)
            # Add current request
            await pipe.zadd(key, {str(now): now})
            # Set expiry
            await pipe.expire(key, WINDOW_SECONDS * 2)

            results = await pipe.execute()
            count = results[1]  # zcard result

            if count >= limit:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Rate limit exceeded: {limit} requests per minute. Try again later.",
                    headers={"Retry-After": str(WINDOW_SECONDS)},
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"Redis rate limit check failed: {e} — allowing request")

    def _check_memory(self, key: str, limit: int, now: float) -> None:
        window_start = now - WINDOW_SECONDS
        # Clean old timestamps
        self._memory[key] = [t for t in self._memory[key] if t > window_start]

        if len(self._memory[key]) >= limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded: {limit} requests per minute.",
                headers={"Retry-After": str(WINDOW_SECONDS)},
            )
        self._memory[key].append(now)


# Shared instance
rate_limiter = RateLimiter()