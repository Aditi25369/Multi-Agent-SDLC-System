"""
api/middleware.py — FastAPI Middleware

Adds:
- Request timing
- Request ID tracking
- Security headers
- CORS handling (via FastAPI)
"""

import logging
import time
import uuid

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger(__name__)


class RequestMiddleware(BaseHTTPMiddleware):
    """
    Adds per-request:
    - Unique X-Request-ID header
    - X-Response-Time header
    - Security headers
    - Request logging
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = str(uuid.uuid4())[:8]
        start_time = time.time()

        # Attach request ID to state for use in routes
        request.state.request_id = request_id

        # Process request
        response = await call_next(request)

        # Timing
        elapsed = round((time.time() - start_time) * 1000, 2)

        # Add headers
        response.headers["X-Request-ID"]    = request_id
        response.headers["X-Response-Time"] = f"{elapsed}ms"

        # Security headers
        response.headers["X-Content-Type-Options"]    = "nosniff"
        response.headers["X-Frame-Options"]           = "DENY"
        response.headers["X-XSS-Protection"]          = "1; mode=block"
        response.headers["Referrer-Policy"]           = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"]        = "geolocation=(), microphone=()"

        # Log request
        logger.info(
            f"[{request_id}] {request.method} {request.url.path} "
            f"→ {response.status_code} ({elapsed}ms)"
        )

        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Global rate limit for unauthenticated requests.
    Per-user rate limiting is handled in individual routes.
    """

    # Simple IP-based limit for unauth'd requests
    _ip_counts: dict = {}

    async def dispatch(self, request: Request, call_next) -> Response:
        # Skip rate limiting for auth endpoints and health check
        skip_paths = {"/health", "/auth/login", "/auth/register", "/docs", "/openapi.json"}
        if request.url.path in skip_paths:
            return await call_next(request)

        # Check if authenticated (has Bearer token)
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            # Authenticated — per-user rate limit handled in routes
            return await call_next(request)

        # Unauthenticated — basic IP rate limit (20 req/min)
        client_ip = request.client.host if request.client else "unknown"
        now = time.time()
        window_start = now - 60

        if client_ip not in self._ip_counts:
            self._ip_counts[client_ip] = []

        # Clean old entries
        self._ip_counts[client_ip] = [
            t for t in self._ip_counts[client_ip] if t > window_start
        ]

        if len(self._ip_counts[client_ip]) >= 20:
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please authenticate."},
                headers={"Retry-After": "60"},
            )

        self._ip_counts[client_ip].append(now)
        return await call_next(request)