"""
core/cost_tracker.py — #6 Cost & Token Tracking

Tracks per-agent, per-run token usage and USD cost.
Persists to Redis so stats survive restarts.
"""

import json
import logging
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MODEL_COSTS: Dict[str, Dict[str, float]] = {
    "claude-sonnet-4-20250514":  {"input": 3.00,  "output": 15.00},
    "claude-haiku-4-5-20251001": {"input": 0.80,  "output": 4.00},
    "claude-opus-4-20250514":    {"input": 15.00, "output": 75.00},
    "gpt-4o":                    {"input": 5.00,  "output": 15.00},
    "gpt-4o-mini":               {"input": 0.15,  "output": 0.60},
    "gemini-2.0-flash":          {"input": 0.10,  "output": 0.40},
    "gemini-1.5-pro":            {"input": 3.50,  "output": 10.50},
    "llama3":                    {"input": 0.00,  "output": 0.00},
    "codellama":                 {"input": 0.00,  "output": 0.00},
    "mistral":                   {"input": 0.00,  "output": 0.00},
}


@dataclass
class AgentUsage:
    agent_name:    str
    calls:         int   = 0
    input_tokens:  int   = 0
    output_tokens: int   = 0
    cost_usd:      float = 0.0
    models_used:   List[str] = field(default_factory=list)
    errors:        int   = 0

    def to_dict(self) -> Dict:
        return asdict(self)


@dataclass
class RunCost:
    run_id:       str
    project_name: str
    started_at:   str
    agents:       Dict[str, AgentUsage] = field(default_factory=dict)
    total_cost:   float = 0.0
    total_tokens: int   = 0
    completed_at: Optional[str] = None

    def add_usage(
        self,
        agent_name:    str,
        model:         str,
        input_tokens:  int,
        output_tokens: int,
        cost_usd:      float,
        error:         bool = False,
    ) -> None:
        if agent_name not in self.agents:
            self.agents[agent_name] = AgentUsage(agent_name=agent_name)
        a = self.agents[agent_name]
        a.calls         += 1
        a.input_tokens  += input_tokens
        a.output_tokens += output_tokens
        a.cost_usd      += cost_usd
        if model not in a.models_used:
            a.models_used.append(model)
        if error:
            a.errors += 1
        self.total_cost   += cost_usd
        self.total_tokens += input_tokens + output_tokens

    def to_dict(self) -> Dict:
        return {
            "run_id":         self.run_id,
            "project_name":   self.project_name,
            "started_at":     self.started_at,
            "completed_at":   self.completed_at,
            "total_cost_usd": round(self.total_cost, 6),
            "total_tokens":   self.total_tokens,
            "agents": {k: v.to_dict() for k, v in self.agents.items()},
        }


class CostTracker:
    """
    Tracks token usage and cost across all runs.
    In-memory with optional Redis persistence.
    """

    def __init__(self):
        self._runs:          Dict[str, RunCost] = {}
        self._session_cost:  float = 0.0
        self._session_calls: int   = 0
        self._redis = None

    async def init_redis(self, redis_url: str) -> None:
        try:
            import redis.asyncio as aioredis
            self._redis = await aioredis.from_url(redis_url, decode_responses=True)
            logger.info("✅ CostTracker connected to Redis")
        except Exception as e:
            logger.warning(f"Redis unavailable for CostTracker: {e}")

    # ── Run lifecycle ─────────────────────────────────────────────────────────

    def start_run(self, run_id: str, project_name: str) -> None:
        self._runs[run_id] = RunCost(
            run_id=run_id,
            project_name=project_name,
            started_at=datetime.utcnow().isoformat(),
        )

    def end_run(self, run_id: str) -> None:
        if run_id in self._runs:
            self._runs[run_id].completed_at = datetime.utcnow().isoformat()
            self._persist_run(run_id)

    # ── Record usage ──────────────────────────────────────────────────────────

    def record(
        self,
        run_id:        str,
        agent_name:    str,
        model:         str,
        input_tokens:  int,
        output_tokens: int,
        provider:      str  = "anthropic",
        error:         bool = False,
    ) -> float:
        """Record token usage. Returns USD cost for this call."""
        cost_table = MODEL_COSTS.get(model, {"input": 3.0, "output": 15.0})
        cost = (
            input_tokens  / 1_000_000 * cost_table["input"] +
            output_tokens / 1_000_000 * cost_table["output"]
        )
        if run_id in self._runs:
            self._runs[run_id].add_usage(
                agent_name=agent_name,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost,
                error=error,
            )
        self._session_cost  += cost
        self._session_calls += 1
        logger.info(
            f"💰 [{agent_name}] {model} | "
            f"in={input_tokens} out={output_tokens} | "
            f"${cost:.5f} (session=${self._session_cost:.4f})"
        )
        return cost

    # ── Queries ───────────────────────────────────────────────────────────────

    def get_run_cost(self, run_id: str) -> Optional[Dict]:
        run = self._runs.get(run_id)
        return run.to_dict() if run else None

    def get_session_summary(self) -> Dict[str, Any]:
        return {
            "session_cost_usd": round(self._session_cost, 4),
            "session_calls":    self._session_calls,
            "run_count":        len(self._runs),
            "runs":             [r.to_dict() for r in self._runs.values()],
            "model_costs_ref":  MODEL_COSTS,
        }

    def get_budget_warning(self, budget_usd: float = 1.0) -> Optional[str]:
        if self._session_cost > budget_usd * 0.9:
            return f"⚠️ Session cost ${self._session_cost:.3f} approaching budget ${budget_usd}"
        return None

    # ── Persistence ───────────────────────────────────────────────────────────

    def _persist_run(self, run_id: str) -> None:
        if not self._redis or run_id not in self._runs:
            return
        try:
            import asyncio
            data = json.dumps(self._runs[run_id].to_dict())
            loop = asyncio.get_event_loop()
            loop.create_task(
                self._redis.setex(f"cost:run:{run_id}", 86400 * 7, data)
            )
        except Exception as e:
            logger.debug(f"Cost persist skipped: {e}")


# Shared instance
cost_tracker = CostTracker()