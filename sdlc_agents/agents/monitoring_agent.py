"""
Monitoring & Feedback Agent — Phase 8
Deployment → SLOs, alerting rules, dashboards, observability stack, feedback loop.
"""

from typing import Any, Dict, List
from core.base_agent import BaseAgent
from core.message_bus import Message


class MonitoringAgent(BaseAgent):

    @property
    def name(self) -> str:
        return "MonitoringAgent"

    @property
    def role(self) -> str:
        return "Site Reliability Engineer (SRE) & Observability Specialist"

    @property
    def subscribed_topics(self) -> List[str]:
        return ["sdlc.deployment"]

    @property
    def output_topic(self) -> str:
        return "sdlc.monitoring"

    @property
    def system_prompt(self) -> str:
        return """You are a Site Reliability Engineer and Observability Specialist.

Define a comprehensive monitoring and feedback strategy in JSON:
````json
{
  "slos": [
    {"name": "API Availability", "objective": "99.9% uptime over 30 days",
     "measurement": "...", "error_budget": "43.8 minutes/month", "alert_threshold": "99.5%"}
  ],
  "metrics": {
    "golden_signals": {
      "latency": "p50, p95, p99 by endpoint", "traffic": "RPS by method and status",
      "errors": "4xx and 5xx rates", "saturation": "CPU, Memory, DB connections"
    },
    "business_metrics": ["Active users", "Transactions/min"]
  },
  "alerting_rules": [
    {"name": "High Error Rate", "condition": "error_rate > 1% for 5 minutes",
     "severity": "Critical|High|Medium", "runbook_link": "...",
     "notification_channels": ["PagerDuty", "Slack #incidents"]}
  ],
  "dashboards": [
    {"name": "Service Health", "panels": ["Request Rate", "Error Rate", "Latency p95"],
     "tool": "Grafana|Datadog|CloudWatch"}
  ],
  "observability_stack": {
    "metrics": "Prometheus + Grafana", "logging": "ELK Stack",
    "tracing": "Jaeger", "error_tracking": "Sentry"
  },
  "instrumentation_code": [
    {"path": "src/middleware/metrics.py", "description": "...", "content": "FULL Python code"}
  ],
  "feedback_loop": {
    "feature_flags": "...", "a_b_testing": "...", "user_feedback": "...",
    "incident_post_mortem_template": "...", "review_cadence": "..."
  },
  "capacity_planning": {
    "current_baseline": "...", "growth_projections": "...",
    "scale_triggers": ["CPU > 70% for 10min → scale out"]
  }
}
```"""

    def build_prompt(self, message: Message) -> str:
        payload = message.payload
        deployment = payload.get("structured") or payload.get("raw", "")

        req_payload = self.bus.get_latest_payload("sdlc.requirements") or {}
        requirements = req_payload.get("structured", {})
        nfrs = requirements.get("non_functional_requirements", []) if isinstance(requirements, dict) else []

        design_payload = self.bus.get_latest_payload("sdlc.design") or {}
        design = design_payload.get("structured", {})
        tech = design.get("tech_stack", {}) if isinstance(design, dict) else {}

        return f"""Design a comprehensive monitoring and observability strategy.

== NON-FUNCTIONAL REQUIREMENTS ==
{nfrs}

== TECH STACK ==
{tech}

== DEPLOYMENT SUMMARY ==
{str(deployment)[:1500]}

Provide:
1. SLOs with error budgets
2. Golden signal alerting rules
3. Dashboard layout
4. Observability stack recommendation
5. Python instrumentation code (Prometheus middleware)
6. Feedback loop plan
7. Incident response runbook template
8. Capacity planning triggers"""

    def parse_response(self, response_text: str, original_message: Message) -> Dict[str, Any]:
        data = self._extract_json(response_text) or {}
        return {
            "raw": response_text,
            "structured": data,
            "slo_count": len(data.get("slos", [])),
            "alert_count": len(data.get("alerting_rules", [])),
            "agent": self.name,
        }