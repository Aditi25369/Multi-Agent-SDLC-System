"""
core/memory_manager.py — High-level memory interface for agents.

Agents use this to:
  1. store()  — save knowledge after completing a phase
  2. recall() — retrieve relevant memories before building prompts
  3. format_for_prompt() — format memories as context for Claude
"""

import logging
from typing import Any, Dict, List, Optional

from db.models import AsyncSessionLocal, MemoryType
from db.vector_store import VectorStore

logger = logging.getLogger(__name__)

# Map phase name → memory types to store
PHASE_MEMORY_MAP: Dict[str, MemoryType] = {
    "Requirements Analysis": MemoryType.REQUIREMENT,
    "System Design":         MemoryType.DESIGN,
    "Task Planning":         MemoryType.DECISION,
    "Code Generation":       MemoryType.CODE_PATTERN,
    "Code Review":           MemoryType.BUG_FIX,
    "Testing / QA":          MemoryType.BUG_FIX,
    "Deployment":            MemoryType.CONVENTION,
    "Monitoring & Feedback": MemoryType.CONVENTION,
}

# Memory types relevant to each agent
AGENT_MEMORY_INTEREST: Dict[str, List[MemoryType]] = {
    "RequirementsAgent":    [MemoryType.REQUIREMENT, MemoryType.DECISION],
    "SystemDesignAgent":    [MemoryType.DESIGN, MemoryType.REQUIREMENT, MemoryType.DECISION],
    "TaskPlanningAgent":    [MemoryType.DECISION, MemoryType.CONVENTION],
    "CodeGenerationAgent":  [MemoryType.CODE_PATTERN, MemoryType.BUG_FIX, MemoryType.CONVENTION],
    "CodeReviewAgent":      [MemoryType.BUG_FIX, MemoryType.CONVENTION],
    "TestingAgent":         [MemoryType.BUG_FIX, MemoryType.CODE_PATTERN],
    "DeploymentAgent":      [MemoryType.CONVENTION, MemoryType.DESIGN],
    "MonitoringAgent":      [MemoryType.CONVENTION, MemoryType.DECISION],
}


class MemoryManager:
    """
    Singleton-style manager agents call to store and retrieve memories.
    Each call opens its own DB session to stay decoupled from request sessions.
    """

    # ── Store ─────────────────────────────────────────────────────────────────

    @staticmethod
    async def store_phase_output(
        project_name: str,
        phase_name: str,
        title: str,
        content: str,
        run_id: Optional[str] = None,
        tags: Optional[List[str]] = None,
        importance: float = 0.6,
    ) -> None:
        """Called by orchestrator after each phase completes."""
        memory_type = PHASE_MEMORY_MAP.get(phase_name, MemoryType.DECISION)
        try:
            async with AsyncSessionLocal() as session:
                store = VectorStore(session)
                await store.store(
                    project_name=project_name,
                    memory_type=memory_type,
                    title=title,
                    content=content,
                    phase_name=phase_name,
                    tags=tags or [phase_name, project_name],
                    importance=importance,
                    run_id=run_id,
                )
                await session.commit()
            logger.info(f"🧠 Memory stored: {phase_name} for '{project_name}'")
        except Exception as e:
            logger.error(f"Memory store failed: {e}", exc_info=True)

    @staticmethod
    async def store_bug_fix(
        project_name: str,
        bug_description: str,
        fix_applied: str,
        run_id: Optional[str] = None,
    ) -> None:
        """Store a specific bug + fix for future reference."""
        try:
            async with AsyncSessionLocal() as session:
                store = VectorStore(session)
                await store.store(
                    project_name=project_name,
                    memory_type=MemoryType.BUG_FIX,
                    title=f"Bug Fix: {bug_description[:100]}",
                    content=f"Bug: {bug_description}\n\nFix: {fix_applied}",
                    tags=["bug_fix", project_name],
                    importance=0.8,  # bugs are high importance
                    run_id=run_id,
                )
                await session.commit()
        except Exception as e:
            logger.error(f"Bug fix memory store failed: {e}", exc_info=True)

    # ── Recall ────────────────────────────────────────────────────────────────

    @staticmethod
    async def recall(
        agent_name: str,
        query: str,
        project_name: Optional[str] = None,
        top_k: int = 4,
    ) -> List[Dict[str, Any]]:
        """
        Retrieve relevant memories for an agent.
        Searches across project-specific AND global memories.
        """
        memory_types = AGENT_MEMORY_INTEREST.get(agent_name)
        results = []

        try:
            async with AsyncSessionLocal() as session:
                store = VectorStore(session)

                # Search project-specific memories first
                if project_name:
                    project_results = await store.search(
                        query=query,
                        project_name=project_name,
                        memory_types=memory_types,
                        top_k=top_k,
                    )
                    results.extend(project_results)

                # Also search global memories (other projects)
                if len(results) < top_k:
                    global_results = await store.search(
                        query=query,
                        project_name=None,
                        memory_types=memory_types,
                        top_k=top_k - len(results),
                        min_similarity=0.82,  # higher threshold for cross-project
                    )
                    # Add only if not already in results
                    seen_ids = {r["memory"]["id"] for r in results}
                    for r in global_results:
                        if r["memory"]["id"] not in seen_ids:
                            results.append(r)

                await session.commit()

        except Exception as e:
            logger.error(f"Memory recall failed: {e}", exc_info=True)

        logger.info(
            f"🧠 [{agent_name}] recalled {len(results)} memories "
            f"for query: '{query[:50]}'"
        )
        return results

    # ── Format for prompt ─────────────────────────────────────────────────────

    @staticmethod
    def format_for_prompt(memories: List[Dict[str, Any]]) -> str:
        """
        Format retrieved memories as a context block for Claude.
        Returns empty string if no memories.
        """
        if not memories:
            return ""

        lines = [
            "== 🧠 RELEVANT MEMORY FROM PAST PROJECTS ==",
            "Use this context to maintain consistency and avoid past mistakes:\n",
        ]

        for i, result in enumerate(memories, 1):
            sim = result.get("similarity", 0)
            mem = result.get("memory", {})
            mem_type = mem.get("memory_type", "unknown")
            title = mem.get("title", "Untitled")
            content = mem.get("content", "")
            project = mem.get("project_name", "unknown")
            tags = mem.get("tags", [])

            lines.append(
                f"[Memory {i}] ({mem_type.upper()} | similarity={sim} "
                f"| from={project})"
            )
            lines.append(f"Title: {title}")
            if tags:
                lines.append(f"Tags: {', '.join(tags)}")
            lines.append(f"Content:\n{content[:600]}")
            lines.append("")

        lines.append("== END OF MEMORY CONTEXT ==\n")
        return "\n".join(lines)