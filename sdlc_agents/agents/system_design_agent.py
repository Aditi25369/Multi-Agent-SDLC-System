"""
System Design Agent — Phase 2
Requirements → architecture, tech stack, data models, API contracts.
"""

from typing import Any, Dict, List
from core.base_agent import BaseAgent
from core.message_bus import Message


class SystemDesignAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "SystemDesignAgent"

    @property
    def role(self) -> str:
        return "Principal Software Architect"

    @property
    def subscribed_topics(self) -> List[str]:
        return ["sdlc.requirements"]

    @property
    def output_topic(self) -> str:
        return "sdlc.design"

    @property
    def system_prompt(self) -> str:
        return """You are a Principal Software Architect with expertise in distributed systems and API design.

Given a requirements document, produce a thorough system design in JSON:
``````````json
{
  "architecture_style": "Microservices|Monolith|Serverless|Event-driven",
  "tech_stack": {
    "language": "...", "framework": "...", "database": "...",
    "cache": "...", "message_broker": "...", "hosting": "..."
  },
  "components": [
    {"name": "...", "type": "Service|Database|Queue|Gateway",
     "responsibility": "...", "interfaces": ["REST API"], "dependencies": ["..."]}
  ],
  "data_models": [
    {"entity": "...", "fields": [{"name": "...", "type": "...", "constraints": "..."}],
     "relationships": ["..."]}
  ],
  "api_contracts": [
    {"endpoint": "POST /api/v1/...", "description": "...",
     "request_body": {}, "response": {}, "auth": "Bearer JWT"}
  ],
  "infrastructure": {
    "deployment_target": "AWS|GCP|Azure|Docker|Local",
    "services": ["..."], "scalability_notes": "..."
  },
  "security_considerations": ["..."],
  "design_decisions": [
    {"decision": "...", "rationale": "...", "alternatives_considered": "..."}
  ]
}
`````````"""

    def build_prompt(self, message: Message) -> str:
        payload = message.payload
        structured = payload.get("structured", {})
        raw = payload.get("raw", "No requirements provided.")
        req_text = f"```json\n{str(structured)}\n```" if structured else raw
        return f"""Requirements Document:

{req_text}

Design a complete system architecture. Justify technology choices and highlight trade-offs.
Ensure the design is production-ready, secure, and scalable."""

    def parse_response(self, response_text: str, original_message: Message) -> Dict[str, Any]:
        return {
            "raw": response_text,
            "structured": self._extract_json(response_text) or {},
            "agent": self.name,
        }