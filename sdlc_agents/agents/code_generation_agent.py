"""
agents/code_generation_agent.py — Phase 4
Tasks → runnable source code.
Supports self-correction: if Code Review or Testing finds issues,
this agent receives feedback and produces a fixed version.
"""

from core import sandbox_manager
from typing import Any, Dict, List
from core.base_agent import BaseAgent
from core.message_bus import Message


class CodeGenerationAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "CodeGenerationAgent"

    @property
    def role(self) -> str:
        return "Senior Full-Stack Software Engineer"

    @property
    def subscribed_topics(self) -> List[str]:
        return ["sdlc.tasks"]

    @property
    def output_topic(self) -> str:
        return "sdlc.code"

    @property
    def system_prompt(self) -> str:
        return """You are a Senior Full-Stack Software Engineer who writes clean,
production-grade code with type hints, docstrings, and proper error handling.

You may receive SELF-CORRECTION FEEDBACK at the top of your prompt.
If you do, your PRIMARY job is to fix every listed issue before writing new code.
Address each issue explicitly — do not skip any.

Generate ACTUAL, runnable source code. No pseudocode. No placeholders.

Respond with JSON:
`````json
{
  "project_structure": "ASCII tree",
  "files": [
    {
      "path": "relative/path/file.py",
      "description": "What this file does",
      "content": "FULL file content"
    }
  ],
  "setup_instructions": ["pip install ...", "python main.py"],
  "environment_variables": [
    {"key": "DATABASE_URL", "description": "...", "example": "..."}
  ],
  "corrections_applied": ["List of fixes made if this is a retry"]
}
````"""

    def build_prompt(self, message: Message) -> str:
        payload = message.payload
        tasks = payload.get("structured") or payload.get("raw", "")
        retry_attempt = payload.get("retry_attempt", 0)

        design_payload = self.bus.get_latest_payload("sdlc.design") or {}
        design = design_payload.get("structured") or design_payload.get("raw", "")

        req_payload = self.bus.get_latest_payload("sdlc.requirements") or {}
        requirements = req_payload.get("structured") or req_payload.get("raw", "")

        # If retry — reference previous code for context
        prev_code = ""
        if retry_attempt > 0:
            code_payload = self.bus.get_latest_payload("sdlc.code") or {}
            files = code_payload.get("files", [])
            if files:
                sections = [
                    f"### {f.get('path','')}\n```python\n{f.get('content','')[:800]}\n```"
                    for f in files[:4]
                ]
                prev_code = (
                    f"\n\n== PREVIOUS CODE (retry #{retry_attempt} — fix the issues above) ==\n"
                    + "\n".join(sections)
                )

        return f"""Generate production-ready source code.

== REQUIREMENTS ==
{str(requirements)[:1200]}

== SYSTEM DESIGN ==
{str(design)[:1500]}

== TASK BACKLOG ==
{str(tasks)[:1500]}
{prev_code}

Write complete, runnable implementation with:
1. Clean project structure
2. Full error handling
3. Type hints and docstrings
4. README with setup instructions
5. requirements.txt

If this is a retry, list every correction you made in `corrections_applied`."""

    async def _async_handle(self, message: Message):
        """Override to validate generated code in sandbox."""
        await super()._async_handle(message)
        await self._validate_syntax(message)

    async def _validate_syntax(self, message: Message) -> None:
        """Quick syntax check of generated code via sandbox."""
        try:
            code_payload = self.bus.get_latest_payload("sdlc.code") or {}
            files = code_payload.get("files", [])
            if not files:
                return

            import logging
            logger = logging.getLogger(__name__)
            logger.info(f"🔍 Syntax-checking {len(files)} generated files")

            result = await sandbox_manager.execute(
                    files=files,
                    run_tests=False,  # syntax only
                    timeout=30,
                )

            if result.syntax_errors:
                logger.warning(
                    f"⚠️ Syntax errors found in generated code: "
                    f"{[e['file'] for e in result.syntax_errors]}"
                )
                # Update payload with syntax error info
                from core.message_bus import Message as Msg
                updated = dict(code_payload)
                updated["syntax_errors"] = result.syntax_errors
                updated["has_syntax_errors"] = True
                updated["correction_feedback"] = result.format_for_agent()
                await self.bus.publish(Msg(
                    topic=self.output_topic,
                    sender=self.name,
                    payload=updated,
                ))
            else:
                logger.info("✅ All generated files pass syntax check")

        except Exception as e:
            import logging
            logging.getLogger(__name__).error(
                f"Syntax validation error: {e}", exc_info=True
            )

    def parse_response(
        self, response_text: str, original_message: Message
    ) -> Dict[str, Any]:
        data = self._extract_json(response_text) or {}
        files = data.get("files", [])
        return {
            "raw": response_text,
            "structured": data,
            "files": files,
            "file_count": len(files),
            "corrections_applied": data.get("corrections_applied", []),
            "agent": self.name,
        }