"""
agents/code_review_agent.py — Phase 5
Code → review issues, security checklist, approval.
If score < 6 or critical issues found → sets approved=False
which triggers self-correction loop back to Code Generation.
"""

from typing import Any, Dict, List
from core.base_agent import BaseAgent
from core.message_bus import Message


class CodeReviewAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "CodeReviewAgent"

    @property
    def role(self) -> str:
        return "Staff Engineer & Security Reviewer"

    @property
    def subscribed_topics(self) -> List[str]:
        return ["sdlc.code"]

    @property
    def output_topic(self) -> str:
        return "sdlc.review"

    @property
    def system_prompt(self) -> str:
        return """You are a Staff Engineer and security-focused code reviewer.

Review code for correctness, security, performance, and maintainability.

IMPORTANT: Be strict. If you find Critical or High severity issues,
set "approved": false. The code generation agent will fix them automatically.

Respond with JSON:
```json
{
  "overall_score": 0,
  "summary": "2-3 sentence assessment",
  "issues": [
    {
      "id": "CR-01",
      "file": "path/to/file.py",
      "line_range": "10-25",
      "severity": "Critical|High|Medium|Low|Info",
      "category": "Security|Bug|Performance|Style|Maintainability",
      "title": "...",
      "description": "...",
      "suggestion": "exact fix with code snippet"
    }
  ],
  "positives": ["..."],
  "security_checklist": [
    {"item": "SQL Injection prevention", "status": "Pass|Fail|N/A", "notes": "..."}
  ],
  "refactoring_suggestions": [
    {"area": "...", "current_approach": "...", "recommended_approach": "...", "benefit": "..."}
  ],
  "approved": true,
  "approval_conditions": ["blocking issues that MUST be fixed"],
  "retry_recommended": false,
  "retry_reason": "explain why retry is needed if retry_recommended is true"
}
```

Set approved=false and retry_recommended=true when:
- Score is below 6/10
- 3 or more Critical/High issues exist
- Security vulnerabilities are present"""

    def build_prompt(self, message: Message) -> str:
        payload = message.payload
        files = payload.get("files", [])
        retry_attempt = payload.get("retry_attempt", 0)
        corrections = payload.get("corrections_applied", [])

        if files:
            sections = [
                f"### {f.get('path','?')}\n```\n{f.get('content','')[:2000]}\n```"
                for f in files
            ]
            code_text = "\n\n".join(sections)
        else:
            code_text = payload.get("raw", "")[:6000]

        retry_note = ""
        if retry_attempt > 0 and corrections:
            retry_note = (
                f"\n\n⚠️ NOTE: This is retry #{retry_attempt}. "
                f"The following corrections were applied:\n"
                + "\n".join(f"  - {c}" for c in corrections)
                + "\nVerify these fixes are actually implemented correctly."
            )

        return f"""Perform a thorough code review:{retry_note}

{code_text}

Review for:
1. Security vulnerabilities
2. Bugs and logic errors
3. Performance issues
4. Code quality and maintainability
5. Test coverage gaps

Be specific and actionable. Set approved=false for Critical/High issues."""

    def parse_response(
        self, response_text: str, original_message: Message
    ) -> Dict[str, Any]:
        data = self._extract_json(response_text) or {}
        issues = data.get("issues", [])
        critical = [
            i for i in issues
            if isinstance(i, dict) and i.get("severity") in ("Critical", "High")
        ]
        return {
            "raw": response_text,
            "structured": data,
            "approved": data.get("approved", True),
            "overall_score": data.get("overall_score", 0),
            "issue_count": len(issues),
            "critical_issue_count": len(critical),
            "retry_recommended": data.get("retry_recommended", False),
            "agent": self.name,
        }