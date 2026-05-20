"""
agents/testing_agent.py — Phase 6
Writes tests AND executes them in sandbox.
Real pass/fail results fed back to orchestrator.
"""

import asyncio
from typing import Any, Dict, List

from core.base_agent import BaseAgent
from core.message_bus import Message
from core.sandbox_manager import sandbox_manager


class TestingAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "TestingAgent"

    @property
    def role(self) -> str:
        return "Senior QA Engineer & Test Automation Architect"

    @property
    def subscribed_topics(self) -> List[str]:
        return ["sdlc.security"]

    @property
    def output_topic(self) -> str:
        return "sdlc.tests"

    @property
    def system_prompt(self) -> str:
        return """You are a Senior QA Engineer. Write comprehensive pytest test suites.

Tests must be:
- Self-contained (no external services needed)
- Use mocks for database/API calls
- Runnable with just: pytest tests/

Respond with JSON:
```json
{
  "qa_strategy": {
    "approach": "TDD|BDD|Mixed",
    "test_pyramid": {
      "unit_percentage": 70,
      "integration_percentage": 20,
      "e2e_percentage": 10
    },
    "tools": ["pytest", "pytest-asyncio", "unittest.mock"]
  },
  "test_files": [
    {
      "path": "tests/test_xxx.py",
      "description": "...",
      "content": "FULL runnable pytest content"
    },
    {
      "path": "tests/conftest.py",
      "description": "Shared fixtures",
      "content": "FULL conftest content"
    }
  ],
  "test_cases": [
    {
      "id": "TC-01",
      "name": "...",
      "type": "Unit|Integration|API",
      "scenario": "Given ... When ... Then ...",
      "priority": "P0|P1|P2"
    }
  ],
  "coverage_targets": {
    "line_coverage": 85,
    "branch_coverage": 75
  }
}
```

IMPORTANT: Tests must use mocks — no real DB connections, no real HTTP calls.
Use unittest.mock.patch and pytest fixtures for isolation."""

    def build_prompt(self, message: Message) -> str:
        payload = message.payload
        review = payload.get("structured") or payload.get("raw", "")
        retry_attempt = payload.get("retry_attempt", 0)

        code_payload = self.bus.get_latest_payload("sdlc.code") or {}
        files = code_payload.get("files", [])
        sections = [
            f"### {f.get('path','')}\n```python\n{f.get('content','')[:1500]}\n```"
            for f in files[:5]
        ]
        code_text = "\n\n".join(sections) or code_payload.get("raw", "")[:3000]

        sandbox_feedback = payload.get("sandbox_feedback", "")
        sandbox_note = ""
        if sandbox_feedback:
            sandbox_note = (
                f"\n\n⚠️ PREVIOUS SANDBOX EXECUTION RESULTS:\n{sandbox_feedback}\n"
                "Fix any issues found above in this retry."
            )

        retry_note = ""
        if retry_attempt > 0:
            retry_note = f"\n\n⚠️ Retry #{retry_attempt} — be extra thorough."

        return f"""Generate a comprehensive, runnable test suite.{retry_note}{sandbox_note}

== CODE UNDER TEST ==
{code_text}

== CODE REVIEW FEEDBACK ==
{str(review)[:1500]}

Requirements:
1. All tests must use mocks — no real external connections
2. Use pytest fixtures in conftest.py for reusable setup
3. Follow Given/When/Then naming
4. Cover happy path, edge cases, and error cases
5. Tests must be immediately runnable with: pytest tests/"""

    async def _async_handle(self, message: Message):
        """Override to add sandbox execution after test generation."""

        # First: let base class generate tests via Claude
        await super()._async_handle(message)

        # Then: execute generated tests in sandbox
        await self._run_sandbox_validation(message)

    async def _run_sandbox_validation(self, message: Message) -> None:
        """Execute the generated tests in sandbox and publish results."""
        try:
            # Get the generated tests from bus
            test_payload = self.bus.get_latest_payload("sdlc.tests") or {}
            test_files = test_payload.get("test_files", [])

            # Get the generated code to test against
            code_payload = self.bus.get_latest_payload("sdlc.code") or {}
            code_files = code_payload.get("files", [])

            if not test_files and not code_files:
                return

            # Combine code + test files for sandbox
            all_files = code_files + test_files

            import logging
            logger = logging.getLogger(__name__)
            logger.info(
                f"🧪 Running sandbox: {len(code_files)} code files "
                f"+ {len(test_files)} test files"
            )

            # Execute in sandbox
            result = await sandbox_manager.execute(
                files=all_files,
                run_tests=True,
                timeout=60,
            )

            logger.info(f"🧪 Sandbox result: {result.summary}")

            # Publish updated payload with sandbox results
            from core.message_bus import Message as Msg
            updated_payload = dict(test_payload)
            updated_payload["sandbox_execution"] = result.to_dict()
            updated_payload["sandbox_summary"] = result.summary
            updated_payload["has_failures"] = result.has_test_failures
            updated_payload["passed"] = result.passed
            updated_payload["failed"] = result.failed
            updated_payload["total"] = result.total

            # If failures found, add feedback for self-correction
            if result.has_test_failures or not result.success:
                updated_payload["sandbox_feedback"] = result.format_for_agent()
                updated_payload["correction_feedback"] = result.format_for_agent()

            # Re-publish with sandbox results
            await self.bus.publish(Msg(
                topic=self.output_topic,
                sender=self.name,
                payload=updated_payload,
                reply_to=message.message_id,
            ))

        except Exception as e:
            import logging
            logging.getLogger(__name__).error(
                f"Sandbox validation error: {e}", exc_info=True
            )

    def parse_response(
        self, response_text: str, original_message: Message
    ) -> Dict[str, Any]:
        data = self._extract_json(response_text) or {}
        return {
            "raw": response_text,
            "structured": data,
            "test_files": data.get("test_files", []),
            "test_file_count": len(data.get("test_files", [])),
            "test_case_count": len(data.get("test_cases", [])),
            "agent": self.name,
        }