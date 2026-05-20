"""
Deployment Agent — Phase 7
Tests → Dockerfile, docker-compose, GitHub Actions CI/CD, ops runbook.
"""

from typing import Any, Dict, List
from core.base_agent import BaseAgent
from core.message_bus import Message


class DeploymentAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "DeploymentAgent"

    @property
    def role(self) -> str:
        return "Senior DevOps / Platform Engineer"

    @property
    def subscribed_topics(self) -> List[str]:
        return ["sdlc.tests"]

    @property
    def output_topic(self) -> str:
        return "sdlc.deployment"

    @property
    def system_prompt(self) -> str:
        return """You are a Senior DevOps and Platform Engineer specialising in cloud-native deployments.
Produce deployment artefacts in JSON:

````json
{
  "deployment_strategy": "Blue-Green|Rolling|Canary|Recreate",
  "files": [
    {"path": "Dockerfile",               "description": "Multi-stage production Dockerfile", "content": "..."},
    {"path": "docker-compose.yml",        "content": "..."},
    {"path": ".github/workflows/ci-cd.yml","content": "..."},
    {"path": "k8s/deployment.yaml",       "content": "..."}
  ],
  "runbook": {
    "deployment_steps": ["1. ...", "2. ..."],
    "rollback_procedure": ["1. ...", "2. ..."],
    "health_check_urls": ["/health", "/metrics"],
    "common_issues": [{"symptom": "...", "diagnosis": "...", "resolution": "..."}]
  },
  "environment_config": {
    "development": {"notes": "..."}, "staging": {"notes": "..."}, "production": {"notes": "..."}
  },
  "secrets_management": "...",
  "estimated_infrastructure_cost": "..."
}
````
Write complete, copy-paste-ready files with security best practices."""

    def build_prompt(self, message: Message) -> str:
        payload = message.payload
        tests = payload.get("structured") or payload.get("raw", "")

        design_payload = self.bus.get_latest_payload("sdlc.design") or {}
        design = design_payload.get("structured", {})
        tech_stack = design.get("tech_stack", {}) if isinstance(design, dict) else {}

        code_payload = self.bus.get_latest_payload("sdlc.code") or {}
        setup = code_payload.get("structured", {})
        setup_instructions = setup.get("setup_instructions", []) if isinstance(setup, dict) else []

        return f"""Produce deployment artefacts for this application.

== TECH STACK ==
{tech_stack}

== SETUP INSTRUCTIONS ==
{setup_instructions}

== QA SUMMARY ==
{str(tests)[:1500]}

Generate:
1. Multi-stage Dockerfile (optimised for size and security)
2. docker-compose.yml (app, database, cache)
3. GitHub Actions CI/CD workflow (test → build → push → deploy)
4. Kubernetes manifests OR deployment shell script
5. Ops runbook with deployment steps and rollback procedure"""

    def parse_response(self, response_text: str, original_message: Message) -> Dict[str, Any]:
        data = self._extract_json(response_text) or {}
        return {
            "raw": response_text,
            "structured": data,
            "files": data.get("files", []),
            "deployment_strategy": data.get("deployment_strategy", "Unknown"),
            "agent": self.name,
        }