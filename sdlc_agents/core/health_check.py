"""
core/health_check.py — Deep Health Checks

Checks all system dependencies:
  - PostgreSQL connection + query
  - Redis ping + write
  - Anthropic API reachability
  - Disk space (output dir)
  - Memory usage
  - Circuit breaker states
  - DLQ size

Used by GET /health/detailed endpoint.
"""

import logging
import os
import time
from typing import Any, Dict

logger = logging.getLogger(__name__)


class HealthChecker:
    """Runs deep health checks on all system components."""

    async def check_all(self) -> Dict[str, Any]:
        """Run all checks and return aggregated status."""
        start = time.time()
        checks = {}

        # Run all checks concurrently
        import asyncio
        results = await asyncio.gather(
            self._check_postgres(),
            self._check_redis(),
            self._check_anthropic(),
            self._check_disk(),
            self._check_memory(),
            self._check_circuit_breakers(),
            self._check_dlq(),
            return_exceptions=True,
        )

        check_names = [
            "postgres", "redis", "anthropic",
            "disk", "memory", "circuit_breakers", "dlq",
        ]

        for name, result in zip(check_names, results):
            if isinstance(result, Exception):
                checks[name] = {"status": "error", "error": str(result)}
            else:
                checks[name] = result

        # Overall status
        all_healthy = all(
            c.get("status") in ("healthy", "ok", "info")
            for c in checks.values()
        )
        degraded = any(c.get("status") == "degraded" for c in checks.values())

        overall = "healthy"
        if not all_healthy:
            overall = "degraded" if degraded else "unhealthy"

        return {
            "status":       overall,
            "version":      "2.0.0",
            "elapsed_ms":   round((time.time() - start) * 1000, 1),
            "checks":       checks,
            "timestamp":    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }

    async def _check_postgres(self) -> Dict:
        try:
            from db.models import engine
            from sqlalchemy import text as sql_text
            start = time.time()
            async with engine.begin() as conn:
                await conn.execute(sql_text("SELECT 1"))
            latency = round((time.time() - start) * 1000, 1)
            return {"status": "healthy", "latency_ms": latency}
        except Exception as e:
            return {"status": "unhealthy", "error": str(e)}

    async def _check_redis(self) -> Dict:
        try:
            import redis.asyncio as aioredis
            from core.config import settings
            start = time.time()
            r = await aioredis.from_url(settings.REDIS_URL)
            await r.ping()
            # Test write
            await r.setex("health:check", 10, "ok")
            await r.aclose()
            latency = round((time.time() - start) * 1000, 1)
            return {"status": "healthy", "latency_ms": latency}
        except Exception as e:
            return {"status": "unhealthy", "error": str(e)}

    async def _check_anthropic(self) -> Dict:
        try:
            import httpx
            from core.config import settings
            if not settings.ANTHROPIC_API_KEY:
                return {"status": "degraded", "error": "No API key configured"}
            start = time.time()
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.get(
                    "https://api.anthropic.com",
                    headers={"x-api-key": settings.ANTHROPIC_API_KEY},
                )
            latency = round((time.time() - start) * 1000, 1)
            # 401 means API is reachable (just not authenticated at root)
            reachable = resp.status_code in (200, 301, 302, 401, 404)
            return {
                "status":     "healthy" if reachable else "degraded",
                "latency_ms": latency,
                "http_status":resp.status_code,
            }
        except Exception as e:
            return {"status": "degraded", "error": str(e)}

    async def _check_disk(self) -> Dict:
        try:
            import shutil
            from core.config import settings
            total, used, free = shutil.disk_usage(settings.OUTPUT_DIR or ".")
            free_gb  = round(free  / (1024**3), 2)
            total_gb = round(total / (1024**3), 2)
            used_pct = round(used / total * 100, 1)
            status = "healthy"
            if free_gb < 1.0:
                status = "degraded"
            elif free_gb < 0.1:
                status = "unhealthy"
            return {
                "status":    status,
                "free_gb":   free_gb,
                "total_gb":  total_gb,
                "used_pct":  used_pct,
            }
        except Exception as e:
            return {"status": "info", "error": str(e)}

    async def _check_memory(self) -> Dict:
        try:
            import psutil
            mem = psutil.virtual_memory()
            used_pct = mem.percent
            status = "healthy"
            if used_pct > 90:
                status = "degraded"
            elif used_pct > 95:
                status = "unhealthy"
            return {
                "status":       status,
                "used_pct":     used_pct,
                "available_gb": round(mem.available / (1024**3), 2),
                "total_gb":     round(mem.total / (1024**3), 2),
            }
        except ImportError:
            return {"status": "info", "note": "psutil not installed"}
        except Exception as e:
            return {"status": "info", "error": str(e)}

    async def _check_circuit_breakers(self) -> Dict:
        try:
            from core.circuit_breaker import circuit_registry
            stats = circuit_registry.get_all_stats()
            open_circuits = [
                name for name, s in stats.items()
                if s.get("state") == "open"
            ]
            return {
                "status":        "degraded" if open_circuits else "healthy",
                "open_circuits": open_circuits,
                "all_stats":     stats,
            }
        except Exception as e:
            return {"status": "info", "error": str(e)}

    async def _check_dlq(self) -> Dict:
        try:
            from core.dead_letter_queue import dead_letter_queue
            count = await dead_letter_queue.count()
            status = "healthy"
            if count > 10:
                status = "degraded"
            elif count > 50:
                status = "unhealthy"
            return {
                "status":         status,
                "message_count":  count,
                "note": f"{count} failed messages awaiting replay" if count else "Empty",
            }
        except Exception as e:
            return {"status": "info", "error": str(e)}


# Shared instance
health_checker = HealthChecker()