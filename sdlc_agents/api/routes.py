"""
api/routes.py — REST + WebSocket endpoints with HITL support.
"""

import asyncio
import json
import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession

from core.sandbox_manager import sandbox_manager
from api.schemas import SandboxExecutionResponse, SandboxRunRequest, TestResultItem
from core.sandbox_manager import SANDBOX_IMAGE

from core.llm_router import llm_router
from api.schemas import (
    ModelOverrideRequest, UsageStatsResponse,
    AvailableProvidersResponse,
)

from api.schemas import (
    AgentLogResponse, ApprovalRequest, CheckpointResponse,
    RejectionRequest, RunCreateRequest, RunResponse,
    RunSummaryResponse, StatsResponse,
)
from core.config import settings
from core.message_bus import Message, MessageBus
from core.orchestrator import Orchestrator, SDLC_PIPELINE
from db.models import RunStatus, get_db
from db.repository import PipelineRepository
from agents import (
    RequirementsAgent, SystemDesignAgent, TaskPlanningAgent,
    CodeGenerationAgent, CodeReviewAgent, TestingAgent,
    DeploymentAgent, MonitoringAgent,
)

from core.health_check import health_checker
from core.circuit_breaker import circuit_registry
from core.dead_letter_queue import dead_letter_queue
from core.token_budget import budget_manager


logger = logging.getLogger(__name__)
router = APIRouter()

# Active WebSocket connections per run_id
_ws_connections: dict[str, list[WebSocket]] = {}

# Approval events — pipeline waits on these
_approval_events: dict[str, asyncio.Event] = {}
_approval_decisions: dict[str, dict] = {}   # run_id+phase → {approved, feedback}


# ── Helpers ───────────────────────────────────────────────────────────────────

async def broadcast(run_id: str, event: dict) -> None:
    sockets = _ws_connections.get(run_id, [])
    dead = []
    for ws in sockets:
        try:
            await ws.send_text(json.dumps(event))
        except Exception:
            dead.append(ws)
    for d in dead:
        sockets.remove(d)


def _approval_key(run_id: str, phase_name: str) -> str:
    return f"{run_id}::{phase_name}"


# ── Pipeline runner ───────────────────────────────────────────────────────────

async def run_pipeline_task(run_id: str, project_name: str, brief: str) -> None:
    from db.models import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        repo = PipelineRepository(session)
        await repo.update_run_status(run_id, RunStatus.RUNNING)
        await repo.create_phases(run_id, [p.name for p in SDLC_PIPELINE])
        await session.commit()

    bus = MessageBus()
    agents = [
        RequirementsAgent(bus), SystemDesignAgent(bus), TaskPlanningAgent(bus),
        CodeGenerationAgent(bus), CodeReviewAgent(bus), TestingAgent(bus),
        DeploymentAgent(bus), MonitoringAgent(bus),
    ]

    async def on_any_message(message: Message):
        await broadcast(run_id, {
            "type": "agent_message",
            "run_id": run_id,
            "data": {
                "topic": message.topic,
                "sender": message.sender,
                "message_id": message.message_id,
            },
        })
    bus.subscribe("*", lambda m: asyncio.create_task(on_any_message(m)))

    orch = Orchestrator(bus, output_dir=settings.OUTPUT_DIR)

    # Hook into orchestrator to broadcast self-correction events
    original_check = orch._check_for_retry

    async def tracked_check(phase, result, current_idx):
        target = await original_check(phase, result, current_idx)
        if target:
            attempt = orch._retry_counts.get(target, 0) + 1
            await broadcast(run_id, {
                "type": "self_correction",
                "run_id": run_id,
                "data": {
                    "retry_phase": target,
                    "triggered_by": phase.name,
                    "attempt": attempt,
                    "max": 3,
                    "reason": f"{phase.name} found issues requiring fixes",
                },
            })
        return target

    # Patch the orchestrator method
    orch._check_for_retry = tracked_check

    import time
    start = time.time()

    # Checkpoint phase names
    checkpoint_phases = PipelineRepository.CHECKPOINT_PHASES

    try:
        artifacts = await orch.run(brief, project_name)
        elapsed = time.time() - start

        async with AsyncSessionLocal() as session:
            repo = PipelineRepository(session)
            for phase_name, payload in artifacts.get("phases", {}).items():
                await repo.complete_phase(
                    run_id=run_id,
                    phase_name=phase_name,
                    raw_output=payload.get("raw", ""),
                    structured=payload.get("structured"),
                    extra_meta={k: v for k, v in payload.items()
                                if k not in ("raw", "structured", "agent", "files")},
                )

                # If this is a checkpoint → pause and wait for approval
                if phase_name in checkpoint_phases:
                    await session.commit()

                    # Notify UI to show approval panel
                    await broadcast(run_id, {
                        "type": "awaiting_approval",
                        "run_id": run_id,
                        "data": {
                            "phase_name": phase_name,
                            "raw_output": payload.get("raw", "")[:3000],
                        },
                    })

                    # Wait for user decision (timeout 30 min)
                    key = _approval_key(run_id, phase_name)
                    event = asyncio.Event()
                    _approval_events[key] = event

                    try:
                        await asyncio.wait_for(event.wait(), timeout=1800)
                    except asyncio.TimeoutError:
                        await broadcast(run_id, {
                            "type": "error", "run_id": run_id,
                            "data": {"error": f"Approval timeout for {phase_name}"},
                        })
                        return

                    decision = _approval_decisions.get(key, {})
                    if not decision.get("approved"):
                        # Rejected → stop pipeline
                        async with AsyncSessionLocal() as s2:
                            repo2 = PipelineRepository(s2)
                            await repo2.update_run_status(
                                run_id, RunStatus.FAILED,
                                error_message=f"Rejected at {phase_name}: {decision.get('feedback')}"
                            )
                            await s2.commit()
                        await broadcast(run_id, {
                            "type": "rejected", "run_id": run_id,
                            "data": {"phase_name": phase_name,
                                     "feedback": decision.get("feedback")},
                        })
                        return

                    # Approved → continue
                    await broadcast(run_id, {
                        "type": "approved", "run_id": run_id,
                        "data": {"phase_name": phase_name},
                    })

            await repo.update_run_status(run_id, RunStatus.COMPLETED, elapsed_secs=elapsed)
            await session.commit()

        await broadcast(run_id, {
            "type": "done", "run_id": run_id,
            "data": {"elapsed_secs": round(elapsed, 1)},
        })

    except Exception as e:
        logger.error(f"Pipeline {run_id} failed: {e}", exc_info=True)
        async with AsyncSessionLocal() as session:
            repo = PipelineRepository(session)
            await repo.update_run_status(run_id, RunStatus.FAILED, error_message=str(e))
            await session.commit()
        await broadcast(run_id, {"type": "error", "run_id": run_id, "data": {"error": str(e)}})


# ── REST endpoints ────────────────────────────────────────────────────────────

@router.post("/runs", status_code=201)
async def create_run(body: RunCreateRequest, db: AsyncSession = Depends(get_db)):
    repo = PipelineRepository(db)
    run = await repo.create_run(body.project_name, body.brief)
    await db.commit()
    asyncio.create_task(run_pipeline_task(str(run.id), body.project_name, body.brief))
    return {
        "id": str(run.id),
        "project_name": run.project_name,
        "brief": run.brief,
        "status": run.status.value,
        "elapsed_secs": None,
        "error_message": None,
        "created_at": run.created_at.isoformat(),
        "completed_at": None,
        "phases": [],
    }


@router.get("/runs", response_model=List[RunSummaryResponse])
async def list_runs(limit: int = 20, offset: int = 0, db: AsyncSession = Depends(get_db)):
    repo = PipelineRepository(db)
    runs = await repo.list_runs(limit=limit, offset=offset)
    return [
        RunSummaryResponse(
            id=r.id, project_name=r.project_name, status=r.status.value,
            elapsed_secs=r.elapsed_secs, created_at=r.created_at,
            completed_at=r.completed_at, phase_count=len(r.phases or []),
        ) for r in runs
    ]


@router.get("/runs/{run_id}")
async def get_run(run_id: str, db: AsyncSession = Depends(get_db)):
    repo = PipelineRepository(db)
    run = await repo.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run.to_dict()


@router.delete("/runs/{run_id}", status_code=204)
async def delete_run(run_id: str, db: AsyncSession = Depends(get_db)):
    repo = PipelineRepository(db)
    if not await repo.delete_run(run_id):
        raise HTTPException(status_code=404, detail="Run not found")


@router.get("/runs/{run_id}/logs", response_model=List[AgentLogResponse])
async def get_logs(run_id: str, db: AsyncSession = Depends(get_db)):
    repo = PipelineRepository(db)
    return await repo.get_logs(run_id)


@router.get("/runs/{run_id}/checkpoint", response_model=CheckpointResponse)
async def get_checkpoint(run_id: str, db: AsyncSession = Depends(get_db)):
    """Get the current phase awaiting approval."""
    repo = PipelineRepository(db)
    phase = await repo.get_pending_checkpoint(run_id)
    if not phase:
        raise HTTPException(status_code=404, detail="No pending checkpoint")
    return CheckpointResponse(
        run_id=run_id,
        phase_name=phase.phase_name,
        phase_order=phase.phase_order,
        raw_output=phase.raw_output,
        structured=phase.structured,
        is_checkpoint=phase.is_checkpoint,
        status=phase.status.value,
    )


@router.post("/runs/{run_id}/approve/{phase_name}")
async def approve_phase(
    run_id: str, phase_name: str,
    body: ApprovalRequest,
    db: AsyncSession = Depends(get_db),
):
    """Approve a checkpoint — pipeline continues to next phase."""
    repo = PipelineRepository(db)
    phase = await repo.approve_phase(run_id, phase_name, body.feedback)
    if not phase:
        raise HTTPException(status_code=404, detail="Phase not found")
    await db.commit()

    # Signal the waiting pipeline task
    key = _approval_key(run_id, phase_name)
    _approval_decisions[key] = {"approved": True, "feedback": body.feedback}
    if key in _approval_events:
        _approval_events[key].set()

    return {"status": "approved", "phase": phase_name}


@router.post("/runs/{run_id}/reject/{phase_name}")
async def reject_phase(
    run_id: str, phase_name: str,
    body: RejectionRequest,
    db: AsyncSession = Depends(get_db),
):
    """Reject a checkpoint — pipeline stops, feedback saved."""
    repo = PipelineRepository(db)
    phase = await repo.reject_phase(run_id, phase_name, body.feedback)
    if not phase:
        raise HTTPException(status_code=404, detail="Phase not found")
    await db.commit()

    key = _approval_key(run_id, phase_name)
    _approval_decisions[key] = {"approved": False, "feedback": body.feedback}
    if key in _approval_events:
        _approval_events[key].set()

    return {"status": "rejected", "phase": phase_name, "feedback": body.feedback}


@router.get("/stats", response_model=StatsResponse)
async def get_stats(db: AsyncSession = Depends(get_db)):
    repo = PipelineRepository(db)
    return await repo.get_stats()


# ── WebSocket ─────────────────────────────────────────────────────────────────

@router.websocket("/ws/{run_id}")
async def websocket_endpoint(run_id: str, websocket: WebSocket):
    await websocket.accept()
    _ws_connections.setdefault(run_id, []).append(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        conns = _ws_connections.get(run_id, [])
        if websocket in conns:
            conns.remove(websocket)

# ── Memory endpoints ──────────────────────────────────────────────────────────

from db.vector_store import VectorStore
from db.models import MemoryType
from api.schemas import (
    MemoryResponse, MemorySearchRequest,
    MemorySearchResult, MemoryStatsResponse,
)


@router.get("/memories", response_model=List[MemoryResponse])
async def list_memories(
    project_name: Optional[str] = None,
    memory_type: Optional[str] = None,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    """List all stored memories."""
    store = VectorStore(db)
    mem_type = MemoryType(memory_type) if memory_type else None
    memories = await store.list_memories(
        project_name=project_name,
        memory_type=mem_type,
        limit=limit,
    )
    return memories


@router.post("/memories/search", response_model=List[MemorySearchResult])
async def search_memories(
    body: MemorySearchRequest,
    db: AsyncSession = Depends(get_db),
):
    """Semantic search over stored memories."""
    store = VectorStore(db)
    results = await store.search(
        query=body.query,
        project_name=body.project_name,
        top_k=body.top_k,
    )
    return results


@router.delete("/memories/{memory_id}", status_code=204)
async def delete_memory(memory_id: str, db: AsyncSession = Depends(get_db)):
    """Delete a specific memory."""
    store = VectorStore(db)
    deleted = await store.delete_memory(memory_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Memory not found")


@router.get("/memories/stats", response_model=MemoryStatsResponse)
async def memory_stats(db: AsyncSession = Depends(get_db)):
    """Get memory statistics."""
    store = VectorStore(db)
    return await store.get_memory_stats()

@router.post("/sandbox/execute", response_model=SandboxExecutionResponse)
async def execute_in_sandbox(body: SandboxRunRequest):
    """
    Execute code files in an isolated sandbox.
    Runs syntax check + optional pytest.
    """
    result = await sandbox_manager.execute(
        files=body.files,
        run_tests=body.run_tests,
        timeout=body.timeout,
    )
    return result.to_dict()


@router.get("/sandbox/status")
async def sandbox_status():
    """Check if Docker sandbox is available."""
    return {
        "docker_available": sandbox_manager._docker_available,
        "mode": "docker" if sandbox_manager._docker_available else "subprocess",
        "image": SANDBOX_IMAGE if sandbox_manager._docker_available else None,
    }


@router.post("/runs/{run_id}/execute")
async def execute_run_code(run_id: str, db: AsyncSession = Depends(get_db)):
    """Execute the generated code from a specific run in sandbox."""
    repo = PipelineRepository(db)
    run = await repo.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")

    # Find code generation phase
    code_phase = next(
        (p for p in (run.phases or []) if p.phase_name == "Code Generation"),
        None
    )
    if not code_phase or not code_phase.structured:
        raise HTTPException(status_code=404, detail="No generated code found")

    files = code_phase.structured.get("files", [])
    if not files:
        raise HTTPException(status_code=404, detail="No files in generated code")

    # Execute in sandbox
    result = await sandbox_manager.execute(files=files, run_tests=False)

    # Broadcast result to WebSocket
    await broadcast(run_id, {
        "type": "sandbox_result",
        "run_id": run_id,
        "data": result.to_dict(),
    })

    return result.to_dict()

# ── LLM Router endpoints ──────────────────────────────────────────────────────

@router.get("/llm/routing")
async def get_routing_table():
    """Get current agent → model routing table."""
    return llm_router.get_routing_table()


@router.post("/llm/override")
async def set_model_override(body: ModelOverrideRequest):
    """Override which model a specific agent uses."""
    llm_router.set_override(
        agent_name=body.agent_name,
        provider=body.provider,
        model=body.model,
        fallbacks=body.fallbacks,
    )
    return {
        "status": "ok",
        "agent": body.agent_name,
        "provider": body.provider,
        "model": body.model,
    }


@router.delete("/llm/override/{agent_name}")
async def clear_model_override(agent_name: str):
    """Remove override for a specific agent — revert to default."""
    llm_router.clear_override(agent_name)
    return {"status": "ok", "agent": agent_name}


@router.delete("/llm/overrides")
async def clear_all_overrides():
    """Remove all overrides — revert all agents to defaults."""
    llm_router.clear_all_overrides()
    return {"status": "ok"}


@router.get("/llm/usage", response_model=UsageStatsResponse)
async def get_llm_usage():
    """Get token usage and cost breakdown per agent."""
    return llm_router.get_usage_stats()


@router.post("/llm/usage/reset")
async def reset_llm_usage():
    """Reset usage counters."""
    llm_router.reset_stats()
    return {"status": "ok"}


@router.get("/llm/providers")
async def get_available_providers():
    """List all configured providers and their available models."""
    return {
        "providers": llm_router.get_available_providers(),
        "configured": list(llm_router._providers.keys()),
    }

# ── Reliability endpoints ─────────────────────────────────────────────────────

@router.get("/health/detailed")
async def detailed_health():
    """Deep health check of all system components."""
    return await health_checker.check_all()


@router.get("/circuit-breakers")
async def get_circuit_breakers():
    """Get all circuit breaker states."""
    return circuit_registry.get_all_stats()


@router.post("/circuit-breakers/{provider}/reset")
async def reset_circuit_breaker(provider: str):
    """Manually reset a circuit breaker (admin action)."""
    circuit_registry.reset(provider)
    return {"status": "reset", "provider": provider}


@router.post("/circuit-breakers/reset-all")
async def reset_all_circuit_breakers():
    """Reset all circuit breakers."""
    circuit_registry.reset_all()
    return {"status": "all reset"}


@router.get("/dlq")
async def get_dlq(limit: int = 50, offset: int = 0):
    """List dead letter queue messages."""
    messages = await dead_letter_queue.list(limit=limit, offset=offset)
    count    = await dead_letter_queue.count()
    return {"count": count, "messages": messages}


@router.post("/dlq/{msg_id}/replay")
async def replay_dlq_message(msg_id: str):
    """Replay a failed message from DLQ."""
    from core.message_bus import MessageBus
    bus = MessageBus()
    success = await dead_letter_queue.replay(msg_id, bus)
    if not success:
        raise HTTPException(status_code=404, detail="Message not found in DLQ")
    return {"status": "replayed", "msg_id": msg_id}


@router.delete("/dlq/{msg_id}")
async def dismiss_dlq_message(msg_id: str):
    """Remove a message from DLQ without replaying."""
    success = await dead_letter_queue.dismiss(msg_id)
    if not success:
        raise HTTPException(status_code=404, detail="Message not found")
    return {"status": "dismissed"}


@router.delete("/dlq")
async def clear_dlq():
    """Clear all DLQ messages."""
    count = await dead_letter_queue.clear()
    return {"status": "cleared", "count": count}


@router.get("/budget")
async def get_budget_status():
    """Get current token budget status."""
    return budget_manager.get_session_status()


@router.post("/budget/session-limit")
async def set_session_budget(limit_usd: float):
    """Set session-level spending limit."""
    budget_manager.set_session_limit(limit_usd)
    return {"status": "ok", "limit_usd": limit_usd}