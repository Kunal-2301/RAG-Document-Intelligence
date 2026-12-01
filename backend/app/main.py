from __future__ import annotations

import logging
import os
import re
import secrets
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging, request_id_var, trace_id_var

settings = get_settings()
configure_logging(settings.log_level, settings.log_json)
log = logging.getLogger("documind.http")

if settings.langsmith_api_key:  # optional: LangGraph/LangChain pick these up automatically
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_API_KEY", settings.langsmith_api_key)
    os.environ.setdefault("LANGSMITH_PROJECT", settings.langsmith_project)

_TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Request/trace IDs (W3C traceparent compatible), access logging and security headers."""

    async def dispatch(self, request: Request, call_next):
        rid = request.headers.get("x-request-id")
        rid = rid if rid and re.fullmatch(r"[A-Za-z0-9\-]{8,64}", rid) else uuid.uuid4().hex
        m = _TRACEPARENT.match(request.headers.get("traceparent", ""))
        tid = m.group(1) if m else secrets.token_hex(16)
        request_id_var.set(rid)
        trace_id_var.set(tid)
        t0 = time.perf_counter()
        response = await call_next(request)
        ms = int((time.perf_counter() - t0) * 1000)
        response.headers["X-Request-ID"] = rid
        response.headers["traceparent"] = f"00-{tid}-{secrets.token_hex(8)}-01"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.url.path.startswith("/api/") and "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        if request.url.path not in ("/api/v1/health/live",):
            log.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "ms": ms,
                },
            )
        return response


def create_app() -> FastAPI:
    from app.api.v1 import (
        analytics,
        auth,
        chat,
        demo,
        documents,
        evaluations,
        intelligence,
        knowledge_bases,
        reports,
        search,
        system,
        workspaces,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        from app.ai.embeddings.providers import warm_up_models

        warm_up_models()
        yield

    app = FastAPI(
        lifespan=lifespan,
        title="DocuMind AI API",
        version="0.1.0",
        description="Advanced RAG & Document Intelligence Platform. All endpoints are versioned under /api/v1.",
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Requested-With", "X-Request-ID"],
        expose_headers=["X-Request-ID", "X-Highlight-Count", "X-Highlight-Y"],
    )
    install_error_handlers(app)
    for r in (
        system,
        auth,
        workspaces,
        knowledge_bases,
        documents,
        chat,
        search,
        intelligence,
        evaluations,
        reports,
        analytics,
        demo,
    ):
        app.include_router(r.router, prefix="/api/v1")
    return app


app = create_app()
