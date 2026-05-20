"""
agents/security_agent.py — Phase 5.5: Security & Governance Agent

The 9th agent. Runs BETWEEN Code Review and Testing.
Performs deep security scanning:
  - OWASP Top 10 checks
  - Hardcoded secrets detection
  - Dependency vulnerability scan
  - SQL injection patterns
  - Auth/authz gaps
  - Compliance checks (GDPR, SOC2 basics)

If critical vulnerabilities found → blocks pipeline,
triggers self-correction back to Code Generation.
"""

from typing import Any, Dict, List
from core.base_agent import BaseAgent
from core.message_bus import Message


class SecurityAgent(BaseAgent):
    """Phase 5.5: Deep security and governance scan of generated code."""

    @property
    def name(self) -> str:
        return "SecurityAgent"

    @property
    def role(self) -> str:
        return "Senior Application Security Engineer & Compliance Specialist"

    @property
    def subscribed_topics(self) -> List[str]:
        return ["sdlc.review"]

    @property
    def output_topic(self) -> str:
        return "sdlc.security"

    @property
    def system_prompt(self) -> str:
        return """You are a Senior Application Security Engineer and Compliance Specialist
with expertise in OWASP, SANS Top 25, GDPR, and SOC2.

Perform a comprehensive security and governance audit of the provided code.

Respond with JSON:
```json
{
  "security_score": 0,
  "risk_level": "Critical|High|Medium|Low",
  "owasp_findings": [
    {
      "id": "SEC-01",
      "owasp_category": "A01:2021 Broken Access Control",
      "severity": "Critical|High|Medium|Low|Info",
      "file": "path/to/file.py",
      "line_range": "10-25",
      "title": "...",
      "description": "...",
      "remediation": "exact fix with code snippet",
      "cwe_id": "CWE-284"
    }
  ],
  "secrets_scan": {
    "hardcoded_secrets_found": false,
    "findings": [
      {"file": "...", "line": 0, "type": "API Key|Password|Token|...", "masked_value": "sk-****"}
    ]
  },
  "dependency_risks": [
    {"package": "...", "version": "...", "cve": "CVE-...", "severity": "...", "fix": "upgrade to X.X.X"}
  ],
  "auth_audit": {
    "has_authentication": true,
    "has_authorization": true,
    "token_expiry_configured": true,
    "password_hashing": "bcrypt|argon2|plaintext|none",
    "issues": ["..."]
  },
  "injection_risks": [
    {"type": "SQL|NoSQL|Command|LDAP", "file": "...", "description": "...", "remediation": "..."}
  ],
  "compliance": {
    "gdpr_notes": ["..."],
    "data_encryption_at_rest": "yes|no|partial",
    "data_encryption_in_transit": "yes|no|partial",
    "pii_handling": "..."
  },
  "security_headers": [
    {"header": "X-Frame-Options", "status": "present|missing", "recommendation": "..."}
  ],
  "approved": true,
  "blocking_issues": ["Issues that MUST be fixed before deployment"],
  "recommendations": ["Non-blocking improvements"],
  "retry_recommended": false
}
```

Be STRICT. Any hardcoded secret, SQL injection risk, or broken auth = Critical.
Set approved=false and retry_recommended=true for Critical/High findings."""

    def build_prompt(self, message: Message) -> str:
        payload = message.payload
        retry_attempt = payload.get("retry_attempt", 0)

        # Get code files
        code_payload = self.bus.get_latest_payload("sdlc.code") or {}
        files = code_payload.get("files", [])
        if files:
            sections = [
                f"### {f.get('path','?')}\n```python\n{f.get('content','')[:2000]}\n```"
                for f in files
            ]
            code_text = "\n\n".join(sections)
        else:
            code_text = code_payload.get("raw", "")[:6000]

        # Get review findings for context
        review = payload.get("structured") or payload.get("raw", "")

        retry_note = f"\n\n⚠️ Retry #{retry_attempt} — verify all previous issues are fixed." \
            if retry_attempt > 0 else ""

        return f"""Perform a comprehensive security and governance audit.{retry_note}

== CODE UNDER AUDIT ==
{code_text}

== CODE REVIEW CONTEXT ==
{str(review)[:1000]}

Audit for:
1. 🔐 OWASP Top 10 (2021) vulnerabilities
2. 🔑 Hardcoded secrets, API keys, passwords
3. 💉 Injection risks (SQL, command, LDAP)
4. 🔒 Authentication & authorization gaps
5. 📦 Dependency vulnerabilities
6. 🌐 Security headers and CORS
7. 📋 Basic GDPR/compliance considerations
8. 🔏 Sensitive data exposure

Be thorough. Any Critical finding blocks deployment."""

    def parse_response(
        self, response_text: str, original_message: Message
    ) -> Dict[str, Any]:
        data = self._extract_json(response_text) or {}
        owasp = data.get("owasp_findings", [])
        critical = [f for f in owasp if isinstance(f, dict)
                    and f.get("severity") in ("Critical", "High")]
        secrets = data.get("secrets_scan", {})
        has_secrets = secrets.get("hardcoded_secrets_found", False)

        return {
            "raw":              response_text,
            "structured":       data,
            "security_score":   data.get("security_score", 0),
            "risk_level":       data.get("risk_level", "Unknown"),
            "approved":         data.get("approved", True),
            "critical_count":   len(critical),
            "has_secrets":      has_secrets,
            "blocking_issues":  data.get("blocking_issues", []),
            "retry_recommended":data.get("retry_recommended", False),
            "agent":            self.name,
        }