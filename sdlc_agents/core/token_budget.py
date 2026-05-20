"""
core/token_budget.py — Token Budget Controls

Prevents runaway costs by enforcing per-run and
per-session spending limits.

When budget exceeded:
  - Pipeline is stopped gracefully
  - UI notified via WebSocket
  - Run marked as failed with budget reason
  - All future agent calls blocked for that run

Default limits (configurable per run):
  - Per run:     $2.00
  - Per session: $10.00
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, Optional

logger = logging.getLogger(__name__)


@dataclass
class BudgetStatus:
    run_id:          str
    limit_usd:       float
    spent_usd:       float  = 0.0
    is_exceeded:     bool   = False
    exceeded_at:     Optional[str] = None
    calls_made:      int    = 0
    blocked_calls:   int    = 0

    @property
    def remaining_usd(self) -> float:
        return max(0.0, self.limit_usd - self.spent_usd)

    @property
    def usage_pct(self) -> float:
        return (self.spent_usd / self.limit_usd * 100) if self.limit_usd > 0 else 0.0

    def to_dict(self) -> Dict:
        return {
            "run_id":        self.run_id,
            "limit_usd":     round(self.limit_usd, 4),
            "spent_usd":     round(self.spent_usd, 4),
            "remaining_usd": round(self.remaining_usd, 4),
            "usage_pct":     round(self.usage_pct, 1),
            "is_exceeded":   self.is_exceeded,
            "calls_made":    self.calls_made,
            "blocked_calls": self.blocked_calls,
        }


class TokenBudgetManager:
    """
    Tracks and enforces per-run token budgets.

    Agents call check_budget() before each LLM call.
    After each call, record_spend() updates the balance.
    """

    # Default limits
    DEFAULT_RUN_BUDGET_USD:     float = 2.00
    DEFAULT_SESSION_BUDGET_USD: float = 10.00
    WARNING_THRESHOLD:          float = 0.80  # warn at 80%

    def __init__(self):
        self._budgets:       Dict[str, BudgetStatus] = {}
        self._session_spent: float = 0.0
        self._session_limit: float = self.DEFAULT_SESSION_BUDGET_USD
        self._callbacks:     Dict[str, callable] = {}  # run_id → callback

    # ── Run budget lifecycle ──────────────────────────────────────────────────

    def start_run(
        self,
        run_id:    str,
        limit_usd: Optional[float] = None,
    ) -> BudgetStatus:
        """Register a new run with a budget."""
        budget = BudgetStatus(
            run_id=run_id,
            limit_usd=limit_usd or self.DEFAULT_RUN_BUDGET_USD,
        )
        self._budgets[run_id] = budget
        logger.info(
            f"💰 Budget started for run {run_id[:8]}: "
            f"${budget.limit_usd:.2f} limit"
        )
        return budget

    def end_run(self, run_id: str) -> Optional[BudgetStatus]:
        return self._budgets.pop(run_id, None)

    # ── Check & record ────────────────────────────────────────────────────────

    def check_budget(self, run_id: str) -> None:
        """
        Raise BudgetExceededError if run has exceeded its limit.
        Call this BEFORE each LLM API call.
        """
        budget = self._budgets.get(run_id)
        if not budget:
            return  # no budget set — allow

        if budget.is_exceeded:
            budget.blocked_calls += 1
            raise BudgetExceededError(
                f"Run {run_id[:8]} has exceeded budget "
                f"(${budget.spent_usd:.4f} / ${budget.limit_usd:.2f})"
            )

        # Check session budget
        if self._session_spent >= self._session_limit:
            raise BudgetExceededError(
                f"Session budget exceeded "
                f"(${self._session_spent:.4f} / ${self._session_limit:.2f})"
            )

    def record_spend(
        self,
        run_id:    str,
        cost_usd:  float,
        agent_name: str = "",
    ) -> BudgetStatus:
        """
        Record LLM spending for a run.
        Returns updated budget status.
        """
        budget = self._budgets.get(run_id)
        if not budget:
            # Create on-the-fly if not pre-registered
            budget = self.start_run(run_id)

        budget.spent_usd  += cost_usd
        budget.calls_made += 1
        self._session_spent += cost_usd

        pct = budget.usage_pct

        # Warning at 80%
        if pct >= self.WARNING_THRESHOLD * 100 and not budget.is_exceeded:
            logger.warning(
                f"⚠️  Budget warning [{run_id[:8]}]: "
                f"${budget.spent_usd:.4f} / ${budget.limit_usd:.2f} "
                f"({pct:.0f}%)"
            )

        # Exceeded
        if budget.spent_usd >= budget.limit_usd:
            from datetime import datetime, timezone
            budget.is_exceeded  = True
            budget.exceeded_at  = datetime.now(timezone.utc).isoformat()
            logger.error(
                f"🚫 Budget EXCEEDED [{run_id[:8]}]: "
                f"${budget.spent_usd:.4f} > ${budget.limit_usd:.2f} "
                f"after {budget.calls_made} calls"
            )

        logger.debug(
            f"💸 [{agent_name}] spent ${cost_usd:.5f} | "
            f"run total: ${budget.spent_usd:.4f} / ${budget.limit_usd:.2f}"
        )

        return budget

    # ── Queries ───────────────────────────────────────────────────────────────

    def get_status(self, run_id: str) -> Optional[Dict]:
        budget = self._budgets.get(run_id)
        return budget.to_dict() if budget else None

    def get_session_status(self) -> Dict:
        return {
            "session_spent_usd":    round(self._session_spent, 4),
            "session_limit_usd":    round(self._session_limit, 2),
            "session_remaining_usd":round(
                max(0, self._session_limit - self._session_spent), 4
            ),
            "active_runs":          len(self._budgets),
            "runs": {
                run_id: budget.to_dict()
                for run_id, budget in self._budgets.items()
            },
        }

    def set_session_limit(self, limit_usd: float) -> None:
        self._session_limit = limit_usd
        logger.info(f"💰 Session budget limit set to ${limit_usd:.2f}")

    def is_exceeded(self, run_id: str) -> bool:
        budget = self._budgets.get(run_id)
        return budget.is_exceeded if budget else False


class BudgetExceededError(Exception):
    """Raised when a run's token budget is exceeded."""
    pass


# Shared instance
budget_manager = TokenBudgetManager()