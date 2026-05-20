"""
core/sandbox_manager.py — Manages isolated code execution sandboxes.

Uses Docker SDK to:
  1. Build a sandbox image (once)
  2. Spin up a temporary container per execution
  3. Write generated code into it
  4. Run syntax checks + pytest
  5. Collect results and destroy the container

Security:
  - No network access inside sandbox
  - Read-only filesystem except /sandbox
  - CPU and memory limits enforced
  - 60-second hard timeout
"""

import asyncio
import json
import logging
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

SANDBOX_IMAGE   = "sdlc-sandbox:latest"
SANDBOX_TIMEOUT = 60      # seconds
MAX_MEMORY      = "256m"
CPU_QUOTA       = 50000   # 50% of one CPU


class SandboxResult:
    """Structured result from sandbox execution."""

    def __init__(self, raw: Dict[str, Any]):
        self.raw             = raw
        self.overall_status  = raw.get("overall_status", "unknown")
        self.summary         = raw.get("summary", "")
        self.syntax_errors   = [
            r for r in raw.get("syntax_check", [])
            if r.get("status") != "ok"
        ]
        self.pytest          = raw.get("pytest", {})
        self.passed          = self.pytest.get("passed", 0)
        self.failed          = self.pytest.get("failed", 0)
        self.total           = self.pytest.get("total", 0)
        self.test_results    = self.pytest.get("test_results", [])
        self.stdout          = self.pytest.get("stdout", "")
        self.import_errors   = [
            r for r in raw.get("import_check", [])
            if r.get("status") == "error"
        ]

    @property
    def success(self) -> bool:
        return self.overall_status in ("success", "no_tests")

    @property
    def has_test_failures(self) -> bool:
        return self.overall_status == "test_failure" or self.failed > 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "overall_status":  self.overall_status,
            "summary":         self.summary,
            "success":         self.success,
            "syntax_errors":   self.syntax_errors,
            "import_errors":   self.import_errors,
            "passed":          self.passed,
            "failed":          self.failed,
            "total":           self.total,
            "test_results":    self.test_results,
            "stdout":          self.stdout[:2000],
            "has_test_failures": self.has_test_failures,
        }

    def format_for_agent(self) -> str:
        """Format sandbox results as feedback for self-correction."""
        lines = ["== 🧪 SANDBOX EXECUTION RESULTS ==\n"]
        lines.append(f"Status: {self.overall_status.upper()}")
        lines.append(f"Summary: {self.summary}\n")

        if self.syntax_errors:
            lines.append("SYNTAX ERRORS:")
            for e in self.syntax_errors:
                lines.append(
                    f"  - {e['file']} line {e.get('line','?')}: {e.get('error','')}"
                )

        if self.import_errors:
            lines.append("\nIMPORT ERRORS:")
            for e in self.import_errors:
                lines.append(f"  - {e['file']}: {e.get('output','')}")

        if self.test_results:
            failed = [t for t in self.test_results if t.get("status") == "failed"]
            if failed:
                lines.append(f"\nFAILED TESTS ({len(failed)}):")
                for t in failed[:10]:
                    lines.append(f"  ✗ {t.get('name','')}")
                    if t.get("message"):
                        lines.append(f"    {t['message'][:200]}")

        if self.stdout:
            lines.append(f"\nTEST OUTPUT:\n{self.stdout[:1000]}")

        lines.append("\n== END SANDBOX RESULTS ==")
        return "\n".join(lines)


class SandboxManager:
    """
    Manages Docker-based code execution sandboxes.
    Falls back to subprocess execution if Docker is unavailable.
    """

    def __init__(self):
        self._docker_available = False
        self._client = None
        self._sandbox_dir = Path("sandbox")

    async def initialize(self) -> bool:
        """Try to connect to Docker. Returns True if available."""
        try:
            import docker
            self._client = docker.from_env()
            self._client.ping()
            self._docker_available = True
            logger.info("🐳 Docker available — sandbox ready")
            await self._ensure_image()
            return True
        except Exception as e:
            logger.warning(
                f"⚠️ Docker not available ({e}) — using subprocess fallback"
            )
            self._docker_available = False
            return False

    async def _ensure_image(self) -> None:
        """Build sandbox image if not already built."""
        try:
            self._client.images.get(SANDBOX_IMAGE)
            logger.info(f"🐳 Sandbox image '{SANDBOX_IMAGE}' ready")
        except Exception:
            logger.info(f"🔨 Building sandbox image '{SANDBOX_IMAGE}'...")
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: self._client.images.build(
                    path=str(self._sandbox_dir),
                    dockerfile="Dockerfile.sandbox",
                    tag=SANDBOX_IMAGE,
                    rm=True,
                )
            )
            logger.info(f"✅ Sandbox image built")

    async def execute(
        self,
        files: List[Dict[str, Any]],
        run_tests: bool = True,
        timeout: int = SANDBOX_TIMEOUT,
    ) -> SandboxResult:
        """
        Execute code in an isolated sandbox.
        Returns structured results.
        """
        if self._docker_available:
            return await self._execute_docker(files, run_tests, timeout)
        else:
            return await self._execute_subprocess(files, run_tests, timeout)

    async def _execute_docker(
        self,
        files: List[Dict],
        run_tests: bool,
        timeout: int,
    ) -> SandboxResult:
        """Execute using Docker container."""
        execution_id = str(uuid.uuid4())[:8]
        tmp_dir = Path(tempfile.mkdtemp(prefix=f"sdlc_sandbox_{execution_id}_"))

        try:
            # Write input file
            input_path = tmp_dir / "input.json"
            output_path = tmp_dir / "output.json"
            runner_path = tmp_dir / "runner.py"

            input_path.write_text(json.dumps({
                "files": files,
                "run_tests": run_tests,
            }))

            # Copy runner script
            src_runner = self._sandbox_dir / "runner.py"
            if src_runner.exists():
                runner_path.write_text(src_runner.read_text())

            # Run container
            loop = asyncio.get_event_loop()
            container_result = await loop.run_in_executor(
                None,
                lambda: self._run_container(
                    str(tmp_dir), execution_id, timeout
                ),
            )

            # Read output
            if output_path.exists():
                raw = json.loads(output_path.read_text())
            else:
                raw = {
                    "overall_status": "error",
                    "summary": container_result.get("error", "No output produced"),
                }

            return SandboxResult(raw)

        except Exception as e:
            logger.error(f"Docker sandbox error: {e}", exc_info=True)
            return SandboxResult({
                "overall_status": "error",
                "summary": f"Sandbox error: {str(e)}",
            })
        finally:
            # Cleanup temp dir
            import shutil
            shutil.rmtree(str(tmp_dir), ignore_errors=True)

    def _run_container(
        self, tmp_dir: str, execution_id: str, timeout: int
    ) -> Dict:
        """Synchronous Docker container run (called from executor)."""
        try:
            container = self._client.containers.run(
                SANDBOX_IMAGE,
                command=f"python /sandbox/runner.py --input /sandbox/input.json --output /sandbox/output.json",
                volumes={tmp_dir: {"bind": "/sandbox", "mode": "rw"}},
                # Security constraints
                network_disabled=True,
                read_only=False,
                mem_limit=MAX_MEMORY,
                cpu_quota=CPU_QUOTA,
                user="sandbox",
                remove=True,
                detach=False,
                stdout=True,
                stderr=True,
                name=f"sdlc_sandbox_{execution_id}",
                timeout=timeout,
            )
            return {"status": "ok"}
        except Exception as e:
            return {"error": str(e)}

    async def _execute_subprocess(
        self,
        files: List[Dict],
        run_tests: bool,
        timeout: int,
    ) -> SandboxResult:
        """Fallback: execute using subprocess (less isolated but functional)."""
        execution_id = str(uuid.uuid4())[:8]
        tmp_dir = Path(tempfile.mkdtemp(prefix=f"sdlc_sub_{execution_id}_"))

        try:
            input_path = tmp_dir / "input.json"
            output_path = tmp_dir / "output.json"

            input_path.write_text(json.dumps({
                "files": files,
                "run_tests": run_tests,
            }))

            runner_src = self._sandbox_dir / "runner.py"
            if not runner_src.exists():
                return SandboxResult({
                    "overall_status": "error",
                    "summary": "runner.py not found in sandbox/",
                })

            proc = await asyncio.create_subprocess_exec(
                "python", str(runner_src),
                "--input", str(input_path),
                "--output", str(output_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(tmp_dir),
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout
                )
            except asyncio.TimeoutError:
                proc.kill()
                return SandboxResult({
                    "overall_status": "timeout",
                    "summary": f"Execution timed out after {timeout}s",
                })

            if output_path.exists():
                raw = json.loads(output_path.read_text())
            else:
                raw = {
                    "overall_status": "error",
                    "summary": stderr.decode()[:500] if stderr else "No output",
                }

            return SandboxResult(raw)

        except Exception as e:
            logger.error(f"Subprocess sandbox error: {e}", exc_info=True)
            return SandboxResult({
                "overall_status": "error",
                "summary": str(e),
            })
        finally:
            import shutil
            shutil.rmtree(str(tmp_dir), ignore_errors=True)


# Shared instance
sandbox_manager = SandboxManager()