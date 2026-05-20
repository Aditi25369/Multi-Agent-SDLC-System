"""
api/server.py — FastAPI application factory.
Now includes auth, middleware, rate limiting, audit logging.
"""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from api.routes import router
from api.auth_routes import auth_router
from api.middleware import RequestMiddleware, RateLimitMiddleware
from core.config import settings
from core.rate_limiter import rate_limiter
from core.audit_log import audit_logger
from db.models import init_db

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("🚀 Starting SDLC Agent API server...")

    # Database
    await init_db()
    logger.info("✅ Database tables ready")

    # Redis for rate limiting + audit
    await rate_limiter.init_redis(settings.REDIS_URL)

    # Cost tracker
    from core.cost_tracker import cost_tracker
    await cost_tracker.init_redis(settings.REDIS_URL)

    # Sandbox
    from core.sandbox_manager import sandbox_manager
    await sandbox_manager.initialize()

    # LLM Router
    from core.llm_router import llm_router
    llm_router.initialize()
    logger.info(f"🤖 LLM Router ready — providers: {list(llm_router._providers.keys())}")

    # Task queue
    from core.task_queue import task_queue
    mode = task_queue.initialize()
    logger.info(f"📬 Task queue mode: {mode}")

    # Ensure output dirs
    Path(settings.OUTPUT_DIR).mkdir(exist_ok=True)
    Path("logs").mkdir(exist_ok=True)

    yield
    logger.info("👋 Shutting down API server")


app = FastAPI(
    title="SDLC Multi-Agent System",
    description="Automates the Software Development Life Cycle using specialised AI agents.",
    version="2.0.0",
    lifespan=lifespan,
)

# ── Middleware (order matters — first added = outermost) ──────────────────────
app.add_middleware(RequestMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routes ────────────────────────────────────────────────────────────────────
app.include_router(auth_router, prefix="/api", tags=["auth"])
app.include_router(router,      prefix="/api", tags=["pipeline"])

# ── Static files + frontend ───────────────────────────────────────────────────
frontend_dir = Path(__file__).parent.parent / "frontend"
if frontend_dir.exists():
    app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")

    @app.get("/", include_in_schema=False)
    async def serve_frontend():
        return FileResponse(str(frontend_dir / "index.html"))

    @app.get("/login", include_in_schema=False)
    async def serve_login():
        login_path = frontend_dir / "login.html"
        if login_path.exists():
            return FileResponse(str(login_path))
        return FileResponse(str(frontend_dir / "index.html"))


@app.get("/health")
async def health():
    return {"status": "ok", "version": "2.0.0"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "api.server:app",
        host=settings.API_HOST,
        port=settings.API_PORT,
        reload=settings.API_RELOAD,
        log_level=settings.LOG_LEVEL.lower(),
    )