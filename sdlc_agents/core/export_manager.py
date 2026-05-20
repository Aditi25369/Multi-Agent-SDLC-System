"""
core/export_manager.py — #8 Export Generated Projects as ZIP

Creates downloadable ZIP archives containing:
  - All generated source code files
  - Dockerfile + docker-compose
  - Generated tests
  - Deployment config
  - README + full pipeline report
"""

import io
import json
import logging
import zipfile
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class ExportManager:
    """Creates ZIP exports of generated project artefacts."""

    def create_zip(
        self,
        project_name: str,
        run_data:     Dict[str, Any],
        phases:       List[Dict],
    ) -> bytes:
        """Build an in-memory ZIP and return its bytes."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            self._add_code_files(zf, phases)
            self._add_test_files(zf, phases)
            self._add_deployment_files(zf, phases)
            self._add_report(zf, project_name, run_data, phases)
            self._add_meta(zf, project_name, run_data)
        buf.seek(0)
        return buf.read()

    # ── Internal builders ─────────────────────────────────────────────────────

    def _add_code_files(self, zf: zipfile.ZipFile, phases: List[Dict]) -> None:
        code_phase = self._find_phase(phases, "Code Generation")
        if not code_phase:
            return
        structured = code_phase.get("structured") or {}
        for f in structured.get("files", []):
            path    = f.get("path", "")
            content = f.get("content", "")
            if path and content:
                zf.writestr(f"src/{path}", content)
        structure = structured.get("project_structure", "")
        if structure:
            zf.writestr("src/PROJECT_STRUCTURE.txt", structure)
        setup = structured.get("setup_instructions", [])
        if setup:
            zf.writestr(
                "src/SETUP.md",
                "# Setup Instructions\n\n" + "\n".join(f"{i+1}. {s}" for i, s in enumerate(setup))
            )

    def _add_test_files(self, zf: zipfile.ZipFile, phases: List[Dict]) -> None:
        test_phase = self._find_phase(phases, "Testing / QA")
        if not test_phase:
            return
        structured = test_phase.get("structured") or {}
        for f in structured.get("test_files", []):
            path    = f.get("path", "").lstrip("tests/")
            content = f.get("content", "")
            if path and content:
                zf.writestr(f"tests/{path}", content)
        strategy = structured.get("qa_strategy", {})
        if strategy:
            zf.writestr(
                "tests/QA_STRATEGY.md",
                "# QA Strategy\n\n```json\n" + json.dumps(strategy, indent=2) + "\n```"
            )
        sandbox = test_phase.get("sandbox_execution", {})
        if sandbox:
            zf.writestr("tests/SANDBOX_RESULTS.json", json.dumps(sandbox, indent=2))

    def _add_deployment_files(self, zf: zipfile.ZipFile, phases: List[Dict]) -> None:
        deploy_phase = self._find_phase(phases, "Deployment")
        if not deploy_phase:
            return
        structured = deploy_phase.get("structured") or {}
        for f in structured.get("files", []):
            path    = f.get("path", "")
            content = f.get("content", "")
            if path and content:
                zf.writestr(f"deploy/{path}", content)
        runbook = structured.get("runbook", {})
        if runbook:
            lines = ["# Operations Runbook\n"]
            for step in runbook.get("deployment_steps", []):
                lines.append(f"{step}\n")
            lines.append("\n## Rollback\n")
            for step in runbook.get("rollback_procedure", []):
                lines.append(f"{step}\n")
            zf.writestr("deploy/RUNBOOK.md", "\n".join(lines))

    def _add_report(
        self,
        zf:           zipfile.ZipFile,
        project_name: str,
        run_data:     Dict,
        phases:       List[Dict],
    ) -> None:
        lines = [
            f"# SDLC Pipeline Report — {project_name}",
            f"\n**Generated:** {datetime.utcnow().isoformat()} UTC",
            f"**Run ID:** {run_data.get('id', 'unknown')}",
            f"**Status:** {run_data.get('status', 'unknown')}",
            f"**Duration:** {run_data.get('elapsed_secs', '?')}s\n",
            "---\n",
            "## Project Brief\n",
            f"```\n{run_data.get('brief', '')}\n```\n",
        ]
        for phase in phases:
            name    = phase.get("phase_name", "Unknown")
            status  = phase.get("status", "unknown")
            retries = phase.get("retry_count", 0)
            lines.append(f"\n## Phase: {name}\n")
            lines.append(f"**Status:** {status}")
            if retries:
                lines.append(f" | **Retries:** {retries}")
            lines.append("\n")
            raw = phase.get("raw_output", "") or ""
            if raw:
                lines.append(f"```\n{raw[:3000]}\n```\n")
        zf.writestr("PIPELINE_REPORT.md", "\n".join(lines))

    def _add_meta(
        self,
        zf:           zipfile.ZipFile,
        project_name: str,
        run_data:     Dict,
    ) -> None:
        zf.writestr("run_data.json", json.dumps(run_data, indent=2, default=str))
        readme = f"""# {project_name}

> Generated by SDLC Agent System on {datetime.utcnow().strftime('%Y-%m-%d')}

## Contents
src/               ← Generated source code
tests/             ← Generated test suite
deploy/            ← Dockerfile, docker-compose, CI/CD
PIPELINE_REPORT.md ← Full pipeline report
run_data.json      ← Raw pipeline data"""
        zf.writestr("README.md", readme)

    def _find_phase(self, phases: List[Dict], name: str) -> Optional[Dict]:
        """Find a phase by name (case-insensitive)."""
        for p in phases:
            if p.get("phase_name", "").lower().strip() == name.lower().strip():
                return p
        return None


# Shared instance
export_manager = ExportManager()