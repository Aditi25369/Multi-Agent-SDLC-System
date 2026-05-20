"""
core/orchestrator.py — Master controller with HITL + Self-Correction loops.

Self-correction flow:
  - After Code Review: if score < 6 or critical issues → retry Code Generation
  - After Testing: if failures detected → retry Code Generation with bug report
  - After any phase rejection: retry that phase with user feedback
  - Max MAX_RETRIES attempts per phase before moving on
"""

from core.memory_manager import MemoryManager
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from core.memory_manager import MemoryManager
from core.message_bus import Message, MessageBus
from core.token_budget import budget_manager, BudgetExceededError
from core.dead_letter_queue import dead_letter_queue
logger = logging.getLogger(__name__)

MAX_RETRIES = 3  # max self-correction cycles per phase


@dataclass
class Phase:
    name: str
    trigger_topic: str
    result_topic: str
    description: str = ""
    timeout: float = 300.0
    # Self-correction config
    can_trigger_retry: bool = False       # can this phase trigger a retry?
    retry_target_phase: Optional[str] = None  # which phase to retry?
    retry_topic: Optional[str] = None    # topic to re-trigger retry phase


SDLC_PIPELINE: List[Phase] = [
    Phase(
        name="Requirements Analysis",
        trigger_topic="sdlc.brief",
        result_topic="sdlc.requirements",
        description="Brief → structured requirements",
    ),
    Phase(
        name="System Design",
        trigger_topic="sdlc.requirements",
        result_topic="sdlc.design",
        description="Requirements → architecture",
    ),
    Phase(
        name="Task Planning",
        trigger_topic="sdlc.design",
        result_topic="sdlc.tasks",
        description="Design → sprint-ready tasks",
    ),
    Phase(
        name="Code Generation",
        trigger_topic="sdlc.tasks",
        result_topic="sdlc.code",
        description="Tasks → source code",
    ),
    Phase(
        name="Code Review",
        trigger_topic="sdlc.code",
        result_topic="sdlc.review",
        description="Code → review comments",
        can_trigger_retry=True,
        retry_target_phase="Code Generation",
        retry_topic="sdlc.tasks",
    ),
    Phase(
        name="Security Scan",
        trigger_topic="sdlc.review",
        result_topic="sdlc.security",
        description="Code → OWASP + secrets + compliance audit",
        can_trigger_retry=True,
        retry_target_phase="Code Generation",
        retry_topic="sdlc.tasks",
    ),
    # Then update Testing to listen on sdlc.security instead of sdlc.review:
    Phase(
        name="Testing / QA",
        trigger_topic="sdlc.security",   # ← changed from sdlc.review
        result_topic="sdlc.tests",
        description="Code + security scan → test suite",
        can_trigger_retry=True,
        retry_target_phase="Code Generation",
        retry_topic="sdlc.tasks",
    ),
    Phase(
        name="Deployment",
        trigger_topic="sdlc.tests",
        result_topic="sdlc.deployment",
        description="Tests → deployment artefacts",
    ),
    Phase(
        name="Monitoring & Feedback",
        trigger_topic="sdlc.deployment",
        result_topic="sdlc.monitoring",
        description="Deployment → monitoring plan",
    ),
]

# Map phase name → Phase object for quick lookup
PHASE_MAP: Dict[str, Phase] = {p.name: p for p in SDLC_PIPELINE}


class Orchestrator:
    """
    Drives the SDLC pipeline with:
    - Linear phase sequencing
    - HITL checkpoint pausing
    - Self-correction retry loops
    """

    def __init__(self, bus: MessageBus, output_dir: str = "output"):
        self.bus = bus
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts: Dict[str, Any] = {}
        self._phase_results: Dict[str, asyncio.Event] = {}
        self._phase_payloads: Dict[str, Dict] = {}
        self._retry_counts: Dict[str, int] = {}  # phase_name → retry count

        for phase in SDLC_PIPELINE:
            self.bus.subscribe(phase.result_topic, self._collect_result)

        self.bus.subscribe("agent.error", self._handle_agent_error)
        self.bus.subscribe("agent.budget_exceeded", self._handle_budget_exceeded)

    async def run(
        self,
        project_brief: str,
        project_name: str = "MyProject",
        on_phase_complete: Optional[Callable] = None,
    ) -> Dict[str, Any]:
        logger.info("=" * 60)
        logger.info(f"🚀 Starting SDLC pipeline for: {project_name}")
        logger.info("=" * 60)

        self.project_name = project_name
        self.on_phase_complete = on_phase_complete
        start_time = time.time()
        
        budget_manager.start_run(run_id=str(id(self)), limit_usd=2.00)

        self.artifacts.update({
            "project_name": project_name,
            "brief": project_brief,
            "started_at": datetime.now().isoformat(),
            "phases": {},
        })

        for phase in SDLC_PIPELINE:
            self._phase_results[phase.result_topic] = asyncio.Event()
            self._retry_counts[phase.name] = 0

        # Kick off pipeline
        await self.bus.publish(Message(
            topic="sdlc.brief",
            sender="orchestrator",
            payload={"project_name": project_name, "brief": project_brief},
        ))

        i = 0
        while i < len(SDLC_PIPELINE):
            phase = SDLC_PIPELINE[i]

            logger.info(f"\n{'─'*50}")
            logger.info(f"📋 Phase {i+1}/{len(SDLC_PIPELINE)}: {phase.name}"
                        + (f" (retry #{self._retry_counts[phase.name]})"
                           if self._retry_counts[phase.name] > 0 else ""))
            logger.info(f"{'─'*50}")

            await self.bus.dispatch_all()

            try:
                await asyncio.wait_for(
                    self._phase_results[phase.result_topic].wait(),
                    timeout=phase.timeout,
                )
            except asyncio.TimeoutError:
                logger.error(f"⏰ Phase '{phase.name}' timed out")
                break

            await self.bus.dispatch_all()

            result = self._phase_payloads.get(phase.result_topic, {})
            self.artifacts["phases"][phase.name] = result
            # Store phase output in memory
            await MemoryManager.store_phase_output(
                project_name=project_name,
                phase_name=phase.name,
                title=f"{project_name} — {phase.name}",
                content=result.get("raw", "")[:3000],
                run_id=str(self.artifacts.get("run_id", "")),
                importance=0.7,
            )
            logger.info(f"✅ Phase '{phase.name}' complete.")

            # ── Self-correction check ─────────────────────────────────────────
            retry_phase_name = await self._check_for_retry(phase, result, i)
            if retry_phase_name:
                retry_idx = next(
                    (idx for idx, p in enumerate(SDLC_PIPELINE)
                     if p.name == retry_phase_name), None
                )
                if retry_idx is not None:
                    logger.info(
                        f"🔄 Self-correction: retrying '{retry_phase_name}' "
                        f"(attempt {self._retry_counts[retry_phase_name] + 1}/{MAX_RETRIES})"
                    )
                    self._retry_counts[retry_phase_name] += 1

                    # Reset events for retry phase and all phases after it
                    for j in range(retry_idx, len(SDLC_PIPELINE)):
                        p = SDLC_PIPELINE[j]
                        self._phase_results[p.result_topic] = asyncio.Event()

                    # Re-publish trigger with correction feedback
                    feedback = self._build_correction_feedback(phase, result)
                    retry_phase = SDLC_PIPELINE[retry_idx]

                    # Get the previous payload that triggered the retry phase
                    prev_payload = self._phase_payloads.get(
                        SDLC_PIPELINE[retry_idx - 1].result_topic
                        if retry_idx > 0 else "sdlc.brief", {}
                    )
                    prev_payload["correction_feedback"] = feedback
                    prev_payload["retry_attempt"] = self._retry_counts[retry_phase_name]

                    await self.bus.publish(Message(
                        topic=retry_phase.trigger_topic,
                        sender="orchestrator",
                        payload=prev_payload,
                    ))

                    i = retry_idx  # jump back
                    continue

            i += 1

        elapsed = time.time() - start_time
        self.artifacts["elapsed_seconds"] = round(elapsed, 2)
        self.artifacts["completed_at"] = datetime.now().isoformat()
        self._save_artifacts()
        logger.info(f"\n🎉 Pipeline complete in {elapsed:.1f}s")
        return self.artifacts

    async def _check_for_retry(
        self, phase: Phase, result: Dict, current_idx: int
    ) -> Optional[str]:
        """
        Determine if self-correction is needed after this phase.
        Returns the name of the phase to retry, or None.
        """
        if not phase.can_trigger_retry:
            return None

        target = phase.retry_target_phase
        if not target:
            return None

        # Don't retry if already at max
        if self._retry_counts.get(target, 0) >= MAX_RETRIES:
            logger.warning(
                f"⚠️ Max retries ({MAX_RETRIES}) reached for '{target}' — moving on"
            )
            return None

        structured = result.get("structured", {})

        # ── Code Review triggers retry ────────────────────────────────────────
        if phase.name == "Code Review":
            score = result.get("overall_score", 10)
            issues = structured.get("issues", []) if isinstance(structured, dict) else []
            critical_issues = [
                i for i in issues
                if isinstance(i, dict) and i.get("severity") in ("Critical", "High")
            ]
            approved = result.get("approved", True)

            if not approved or score < 6 or len(critical_issues) >= 3:
                logger.info(
                    f"🔴 Code Review triggered retry: "
                    f"score={score}, critical_issues={len(critical_issues)}, "
                    f"approved={approved}"
                )
                return target

        # ── Testing Agent triggers retry ──────────────────────────────────────
        if phase.name == "Testing / QA":
            raw = result.get("raw", "").lower()
            # Look for failure signals in the test output
            failure_signals = [
                "failed", "error", "bug", "fix required",
                "assertion error", "test failure", "broken"
            ]
            has_failures = any(sig in raw for sig in failure_signals)
            test_cases = structured.get("test_cases", []) if isinstance(structured, dict) else []
            failed_tests = [
                t for t in test_cases
                if isinstance(t, dict) and t.get("status") == "failed"
            ]

            if has_failures or len(failed_tests) > 0:
                logger.info(
                    f"🔴 Testing triggered retry: "
                    f"failures detected, failed_tests={len(failed_tests)}"
                )
                return target

        return None

    def _build_correction_feedback(self, phase: Phase, result: Dict) -> str:
        """Build a feedback summary to pass back to the retried agent."""
        structured = result.get("structured", {}) or {}
        lines = [f"⚠️ SELF-CORRECTION FEEDBACK FROM {phase.name.upper()}:"]

        if phase.name == "Code Review":
            score = result.get("overall_score", "?")
            lines.append(f"Overall Score: {score}/10")
            issues = structured.get("issues", [])
            if issues:
                lines.append("\nCritical/High Issues to Fix:")
                for issue in issues:
                    if isinstance(issue, dict) and issue.get("severity") in ("Critical", "High"):
                        lines.append(
                            f"  - [{issue.get('severity')}] {issue.get('title', '')}: "
                            f"{issue.get('description', '')} → {issue.get('suggestion', '')}"
                        )
            conditions = structured.get("approval_conditions", [])
            if conditions:
                lines.append("\nMust Fix Before Approval:")
                for c in conditions:
                    lines.append(f"  - {c}")

        elif phase.name == "Testing / QA":
            lines.append("\nTest Failures Detected — Fix the following:")
            test_cases = structured.get("test_cases", [])
            for t in test_cases:
                if isinstance(t, dict) and t.get("status") == "failed":
                    lines.append(
                        f"  - FAILED: {t.get('name', '')} — {t.get('scenario', '')}"
                    )
            raw = result.get("raw", "")
            if "error" in raw.lower():
                lines.append(f"\nRaw error context:\n{raw[:500]}")

        return "\n".join(lines)

    def _collect_result(self, message: Message):
        topic = message.topic
        self._phase_payloads[topic] = message.payload
        if topic in self._phase_results:
            self._phase_results[topic].set()
    
    def _handle_budget_exceeded(self, message: Message):
        """Stop pipeline when budget exceeded."""
        logger.error(f" Budget exceeded: {message.payload}")
        # Signal all waiting phases to stop
        for event in self._phase_results.values():
            event.set()

    def _handle_agent_error(self, message: Message):
        """Handle agent errors — check if went to DLQ."""
        payload = message.payload
        if payload.get("dlq"):
            logger.warning(
                f" Agent error sent to DLQ: "
                f"{payload.get('source_topic')} | "
                f"{payload.get('error', '')[:100]}"
            )
        else:
            logger.error(f" Agent error: {payload}")

    def _handle_error(self, message: Message):
        logger.error(f" Agent error: {message.payload}")

    def _save_artifacts(self):
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = self.output_dir / f"{self.project_name}_{ts}.json"
        with open(out_path, "w") as f:
            json.dump(self.artifacts, f, indent=2, default=str)
        logger.info(f"💾 Artifacts saved → {out_path}")

        md_path = self.output_dir / f"{self.project_name}_{ts}_report.md"
        self._write_markdown_report(md_path)

    def _write_markdown_report(self, path: Path):
        lines = [
            f"# SDLC Report — {self.artifacts.get('project_name', '')}",
            f"\n**Generated:** {self.artifacts.get('completed_at', '')}",
            f"**Duration:** {self.artifacts.get('elapsed_seconds', '?')}s\n",
            "---\n## Project Brief\n",
            f"```\n{self.artifacts.get('brief', '')}\n```\n",
        ]
        for phase_name, payload in self.artifacts.get("phases", {}).items():
            lines.append(f"\n## {phase_name}\n")
            raw = payload.get("raw") or json.dumps(payload, indent=2)
            lines.append(f"```\n{raw[:4000]}\n```\n")
        path.write_text("\n".join(lines), encoding="utf-8")

