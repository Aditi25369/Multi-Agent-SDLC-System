import asyncio
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


async def _pipeline_entrypoint(run_id: str, project_name: str, brief: str):
    from api.routes import run_pipeline_task
    await run_pipeline_task(run_id, project_name, brief)


class TaskQueue:
    """Simple asyncio-based task queue. No Celery required."""

    @property
    def backend(self) -> str:
        return "asyncio"

    def initialize(self) -> str:
        logger.info("📬 Task queue mode: asyncio")
        return "asyncio"

    async def enqueue_pipeline(
        self,
        run_id:       str,
        project_name: str,
        brief:        str,
    ) -> Dict[str, Any]:
        asyncio.create_task(_pipeline_entrypoint(run_id, project_name, brief))
        logger.info(f"📬 Pipeline started: {run_id}")
        return {"backend": "asyncio", "task_id": run_id, "status": "running"}

    async def get_task_status(self, task_id: str) -> Optional[Dict]:
        return {"task_id": task_id, "status": "running", "backend": "asyncio"}


# Shared instance
task_queue = TaskQueue()