"""
Requirements Analysis Agent — Phase 1
Receives a raw project brief → produces structured requirements JSON.
"""

from typing import Any, Dict, List
from core.base_agent import BaseAgent
from core.message_bus import Message, MessageBus


class RequirementsAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "RequirementsAgent"

    @property
    def role(self) -> str:
        return "Senior Business Analyst & Requirements Engineer"

    @property
    def subscribed_topics(self) -> List[str]:
        return ["sdlc.brief"]

    @property
    def output_topic(self) -> str:
        return "sdlc.requirements"

    @property
    def system_prompt(self) -> str:
        return """You are a Senior Business Analyst and Requirements Engineer with 15 years of experience.
Transform a raw project brief into a comprehensive, structured requirements document.

Always respond with a JSON object inside a ```json code block:
{
  "project_name": "string",
  "summary": "2-3 sentence executive summary",
  "functional_requirements": [
    {"id": "FR-01", "title": "...", "description": "...", "priority": "High|Medium|Low"}
  ],
  "non_functional_requirements": [
    {"id": "NFR-01", "category": "Performance|Security|Scalability|...", "description": "..."}
  ],
  "user_stories": [
    {"id": "US-01", "persona": "...", "action": "...", "benefit": "...", "acceptance_criteria": ["..."]}
  ],
  "constraints": ["..."],
  "assumptions": ["..."],
  "out_of_scope": ["..."]
}"""

    def build_prompt(self, message: Message) -> str:
        payload = message.payload
        return f"""Project Name: {payload.get('project_name', 'Unknown')}

Raw Project Brief:
{payload.get('brief', 'No brief provided.')}

Analyse this brief and produce a comprehensive requirements document in the specified JSON format.
Identify ambiguities, make reasonable assumptions, and define clear acceptance criteria."""

    def parse_response(self, response_text: str, original_message: Message) -> Dict[str, Any]:
        return {
            "raw": response_text,
            "structured": self._extract_json(response_text) or {},
            "agent": self.name,
        }