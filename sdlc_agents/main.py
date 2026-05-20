#!/usr/bin/env python3
"""
main.py — SDLC Multi-Agent System Entry Point

Usage:
    python main.py                         # Run built-in example
    python main.py --brief "Your brief"    # Custom brief
    python main.py --file brief.txt        # Load from file
    python main.py --interactive           # Enter brief interactively
"""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s │ %(levelname)-8s │ %(name)s │ %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("logs/sdlc.log", mode="a"),
    ],
)
logger = logging.getLogger("main")

from core.message_bus import MessageBus
from core.orchestrator import Orchestrator

from agents import (
    RequirementsAgent, SystemDesignAgent, TaskPlanningAgent,
    CodeGenerationAgent, CodeReviewAgent, SecurityAgent,
    TestingAgent, DeploymentAgent, MonitoringAgent,
)

EXAMPLE_BRIEF = """
Project Name: TaskFlow API

Build a RESTful task management API for teams to create, assign, and track tasks.

Core features:
- User registration and JWT-based authentication
- CRUD for Projects and Tasks
- Task assignment to team members
- Task status workflow: TODO → IN_PROGRESS → REVIEW → DONE
- Priority levels: Low, Medium, High, Critical
- Due date tracking with overdue detection
- Filtering and pagination for task lists
- Activity log (who changed what and when)

Technical expectations:
- Python FastAPI backend
- PostgreSQL with SQLAlchemy ORM
- Redis for caching
- Pydantic v2 for validation
- Handle 100+ concurrent users
- Response time < 200ms for list endpoints
- JWT tokens expire after 24 hours
"""


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="SDLC Multi-Agent System")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--brief", "-b", type=str, help="Project brief as a string")
    group.add_argument("--file",  "-f", type=Path, help="Path to a .txt brief file")
    group.add_argument("--interactive", "-i", action="store_true")
    p.add_argument("--project-name", "-n", type=str, default="MyProject")
    p.add_argument("--output-dir",   "-o", type=str, default="output")
    p.add_argument("--verbose",      "-v", action="store_true")
    return p


def assemble_system(output_dir: str = "output"):
    bus = MessageBus()
    agents = [
        RequirementsAgent(bus), SystemDesignAgent(bus), TaskPlanningAgent(bus),
        CodeGenerationAgent(bus), CodeReviewAgent(bus), SecurityAgent(bus),
        TestingAgent(bus), DeploymentAgent(bus), MonitoringAgent(bus),
    ]
    logger.info(f"✅ {len(agents)} agents registered")
    for a in agents:
        logger.info(f"   • {a.name}")
    return bus, Orchestrator(bus, output_dir=output_dir)


async def run(brief: str, project_name: str, output_dir: str) -> None:
    Path("logs").mkdir(exist_ok=True)
    Path(output_dir).mkdir(exist_ok=True)

    bus, orchestrator = assemble_system(output_dir)
    artifacts = await orchestrator.run(brief, project_name)

    print("\n" + "═" * 60)
    print("  SDLC PIPELINE COMPLETE")
    print("═" * 60)
    print(f"  Project  : {artifacts.get('project_name')}")
    print(f"  Duration : {artifacts.get('elapsed_seconds')}s")
    print(f"  Phases   : {len(artifacts.get('phases', {}))}/8 completed")
    print(f"  Output   : {output_dir}/")
    print("═" * 60)

    for phase_name, payload in artifacts.get("phases", {}).items():
        extras = []
        if "file_count"      in payload: extras.append(f"{payload['file_count']} files")
        if "issue_count"     in payload: extras.append(f"{payload['issue_count']} issues")
        if "test_case_count" in payload: extras.append(f"{payload['test_case_count']} tests")
        if "overall_score"   in payload: extras.append(f"score {payload['overall_score']}/10")
        extra_str = f"  [{', '.join(extras)}]" if extras else ""
        print(f"  ✅ {phase_name}{extra_str}")

    print("\n  Check output/ for full artefacts.\n")


def main():
    parser = build_arg_parser()
    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    if args.brief:
        brief, project_name = args.brief, args.project_name
    elif args.file:
        brief, project_name = Path(args.file).read_text(encoding="utf-8"), args.project_name
    elif args.interactive:
        print("\n🤖 SDLC Multi-Agent System")
        project_name = input("Project name: ").strip() or "MyProject"
        print("Enter brief (blank line twice to finish):\n")
        lines = []
        while True:
            line = input()
            if line == "" and lines and lines[-1] == "":
                break
            lines.append(line)
        brief = "\n".join(lines).strip() or EXAMPLE_BRIEF
    else:
        brief, project_name = EXAMPLE_BRIEF, "TaskFlow API"
        logger.info("No brief given — running built-in TaskFlow API example")

    asyncio.run(run(brief, project_name, args.output_dir))


if __name__ == "__main__":
    main()