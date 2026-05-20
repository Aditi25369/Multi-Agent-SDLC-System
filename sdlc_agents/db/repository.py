"""
db/repository.py — All database read/write operations.
"""

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from db.models import AgentLog, PhaseResult, PhaseStatus, PipelineRun, RunStatus


class PipelineRepository:

    def __init__(self, session: AsyncSession):
        self.session = session

    # ── Pipeline Runs ─────────────────────────────────────────────────────────

    async def create_run(self, project_name: str, brief: str) -> PipelineRun:
        run = PipelineRun(project_name=project_name, brief=brief, status=RunStatus.PENDING)
        self.session.add(run)
        await self.session.flush()
        return run

    async def get_run(self, run_id: str) -> Optional[PipelineRun]:
        result = await self.session.execute(
            select(PipelineRun)
            .options(
                selectinload(PipelineRun.phases),
                selectinload(PipelineRun.agent_logs),
            )
            .where(PipelineRun.id == uuid.UUID(run_id))
        )
        return result.scalar_one_or_none()

    async def list_runs(self, limit: int = 20, offset: int = 0) -> List[PipelineRun]:
        result = await self.session.execute(
            select(PipelineRun)
            .options(selectinload(PipelineRun.phases))
            .order_by(desc(PipelineRun.created_at))
            .limit(limit).offset(offset)
        )
        return list(result.scalars().all())

    async def update_run_status(self, run_id: str, status: RunStatus,
                                 elapsed_secs: Optional[float] = None,
                                 error_message: Optional[str] = None) -> None:
        run = await self.get_run(run_id)
        if not run:
            return
        run.status = status
        if elapsed_secs is not None:
            run.elapsed_secs = elapsed_secs
        if error_message is not None:
            run.error_message = error_message
        if status in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.TIMEOUT):
            run.completed_at = datetime.now(timezone.utc)
        await self.session.flush()

    async def delete_run(self, run_id: str) -> bool:
        run = await self.get_run(run_id)
        if not run:
            return False
        await self.session.delete(run)
        await self.session.flush()
        return True

    # ── Phase Results ─────────────────────────────────────────────────────────

    # Phases that pause for human approval
    CHECKPOINT_PHASES = {
        "Requirements Analysis",
        "System Design",
        "Code Review",
    }

    async def create_phases(self, run_id: str, phase_names: List[str]) -> None:
        for order, name in enumerate(phase_names):
            phase = PhaseResult(
                run_id=uuid.UUID(run_id),
                phase_name=name,
                phase_order=order,
                status=PhaseStatus.PENDING,
                is_checkpoint=(name in self.CHECKPOINT_PHASES),
            )
            self.session.add(phase)
        await self.session.flush()

    async def start_phase(self, run_id: str, phase_name: str, agent_name: str) -> None:
        result = await self.session.execute(
            select(PhaseResult).where(
                PhaseResult.run_id == uuid.UUID(run_id),
                PhaseResult.phase_name == phase_name,
            )
        )
        phase = result.scalar_one_or_none()
        if phase:
            phase.status = PhaseStatus.RUNNING
            phase.agent_name = agent_name
            phase.started_at = datetime.now(timezone.utc)
            await self.session.flush()

    async def complete_phase(self, run_id: str, phase_name: str, raw_output: str,
                              structured: Optional[Dict] = None,
                              extra_meta: Optional[Dict] = None,
                              failed: bool = False) -> None:
        result = await self.session.execute(
            select(PhaseResult).where(
                PhaseResult.run_id == uuid.UUID(run_id),
                PhaseResult.phase_name == phase_name,
            )
        )
        phase = result.scalar_one_or_none()
        if phase:
            # If checkpoint → awaiting approval instead of completed
            if phase.is_checkpoint and not failed:
                phase.status = PhaseStatus.AWAITING_APPROVAL
            else:
                phase.status = PhaseStatus.FAILED if failed else PhaseStatus.COMPLETED
            phase.raw_output = raw_output[:50000]
            phase.structured = structured
            phase.extra_meta = extra_meta or {}
            phase.completed_at = datetime.now(timezone.utc)
            await self.session.flush()

    async def get_phase(self, run_id: str, phase_name: str) -> Optional[PhaseResult]:
        result = await self.session.execute(
            select(PhaseResult).where(
                PhaseResult.run_id == uuid.UUID(run_id),
                PhaseResult.phase_name == phase_name,
            )
        )
        return result.scalar_one_or_none()

    async def increment_retry(self, run_id: str, phase_name: str) -> None:
        """Increment the retry counter for a phase."""
        phase = await self.get_phase(run_id, phase_name)
        if phase:
            phase.retry_count = (phase.retry_count or 0) + 1
            phase.status = PhaseStatus.PENDING  # reset for re-run
            await self.session.flush()


    # ── HITL: Approve / Reject ────────────────────────────────────────────────

    async def approve_phase(self, run_id: str, phase_name: str,
                             feedback: Optional[str] = None) -> Optional[PhaseResult]:
        """Mark a checkpoint phase as approved so pipeline can continue."""
        phase = await self.get_phase(run_id, phase_name)
        if not phase:
            return None
        phase.status = PhaseStatus.APPROVED
        phase.user_feedback = feedback
        phase.approved_at = datetime.now(timezone.utc)
        await self.session.flush()
        return phase

    async def reject_phase(self, run_id: str, phase_name: str,
                            feedback: str) -> Optional[PhaseResult]:
        """Reject a checkpoint — pipeline will retry the phase with feedback."""
        phase = await self.get_phase(run_id, phase_name)
        if not phase:
            return None
        phase.status = PhaseStatus.REJECTED
        phase.user_feedback = feedback
        await self.session.flush()
        return phase

    async def get_pending_checkpoint(self, run_id: str) -> Optional[PhaseResult]:
        """Return the first phase currently awaiting approval."""
        result = await self.session.execute(
            select(PhaseResult).where(
                PhaseResult.run_id == uuid.UUID(run_id),
                PhaseResult.status == PhaseStatus.AWAITING_APPROVAL,
            ).order_by(PhaseResult.phase_order)
        )
        return result.scalars().first()

    # ── Agent Logs ────────────────────────────────────────────────────────────

    async def log_event(self, run_id: str, agent_name: str, event_type: str,
                         topic: Optional[str] = None, message: Optional[str] = None) -> None:
        log = AgentLog(run_id=uuid.UUID(run_id), agent_name=agent_name,
                       event_type=event_type, topic=topic, message=message)
        self.session.add(log)
        await self.session.flush()

    async def get_logs(self, run_id: str, limit: int = 100) -> List[AgentLog]:
        result = await self.session.execute(
            select(AgentLog)
            .where(AgentLog.run_id == uuid.UUID(run_id))
            .order_by(AgentLog.created_at)
            .limit(limit)
        )
        return list(result.scalars().all())

    # ── Stats ─────────────────────────────────────────────────────────────────

    async def get_stats(self) -> Dict[str, Any]:
        from sqlalchemy import func
        total     = await self.session.execute(select(func.count()).select_from(PipelineRun))
        completed = await self.session.execute(
            select(func.count()).select_from(PipelineRun)
            .where(PipelineRun.status == RunStatus.COMPLETED))
        avg_time  = await self.session.execute(
            select(func.avg(PipelineRun.elapsed_secs))
            .where(PipelineRun.status == RunStatus.COMPLETED))
        return {
            "total_runs":       total.scalar() or 0,
            "completed_runs":   completed.scalar() or 0,
            "avg_elapsed_secs": round(avg_time.scalar() or 0, 1),
        }