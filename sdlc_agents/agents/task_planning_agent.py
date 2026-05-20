"""
Task Planning Agent — Phase 3
System design → sprint-ready epics, stories, tasks, risk register.
"""

from typing import Any, Dict, List
from core.base_agent import BaseAgent
from core.message_bus import Message


class TaskPlanningAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "TaskPlanningAgent"

    @property
    def role(self) -> str:
        return "Senior Engineering Manager & Agile Coach"

    @property
    def subscribed_topics(self) -> List[str]:
        return ["sdlc.design"]

    @property
    def output_topic(self) -> str:
        return "sdlc.tasks"

    @property
    def system_prompt(self) -> str:
        return """You are a Senior Engineering Manager and Agile practitioner.
Convert a system design into a concrete, sprint-ready task backlog in JSON:

````````json
{
  "epics": [
    {
      "id": "EP-01", "title": "...", "description": "...",
      "stories": [
        {
          "id": "ST-01", "title": "...", "description": "...",
          "type": "Feature|Chore|Bug|Spike", "points": 1,
          "priority": "P0|P1|P2|P3",
          "acceptance_criteria": ["..."],
          "tasks": [
            {"id": "T-01", "title": "...", "description": "...",
             "estimated_hours": 4, "dependencies": ["T-02"],
             "assignee_role": "Backend Dev|Frontend Dev|DevOps|QA"}
          ]
        }
      ]
    }
  ],
  "sprints": [{"sprint": 1, "goal": "...", "stories": ["ST-01"]}],
  "total_story_points": 0,
  "estimated_duration_weeks": 0,
  "risks": [{"risk": "...", "mitigation": "...", "probability": "High|Medium|Low"}],
  "definition_of_done": ["..."]
}
```````"""

    def build_prompt(self, message: Message) -> str:
        payload = message.payload
        design = payload.get("structured") or payload.get("raw", "No design document.")
        return f"""System Design Document:

{design}

Break into a fully estimated, prioritised backlog.
Plan the first 2-3 sprints. Identify technical risks and blockers."""

    def parse_response(self, response_text: str, original_message: Message) -> Dict[str, Any]:
        return {
            "raw": response_text,
            "structured": self._extract_json(response_text) or {},
            "agent": self.name,
        }