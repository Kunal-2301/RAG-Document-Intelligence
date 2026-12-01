from __future__ import annotations

import shutil

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai.embeddings.providers import default_embedding
from app.ai.ingestion.parsers import ocr_available
from app.ai.ingestion.validation import SUPPORTED
from app.ai.providers.llm import available_providers, get_llm
from app.core.config import get_settings
from app.core.db import get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.redis import get_redis

router = APIRouter(tags=["system"])


@router.get("/health/live")
def live():
    return {"status": "ok"}


@router.get("/health/ready")
def ready(db: Session = Depends(get_db)):
    checks = {}
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001
        checks["database"] = "error"
    try:
        get_redis().ping()
        checks["redis"] = "ok"
    except Exception:  # noqa: BLE001
        checks["redis"] = "error"
    try:
        from app.workers.celery_app import celery

        replies = celery.control.ping(timeout=0.5) if not get_settings().celery_eager else [{"eager": "ok"}]
        checks["worker"] = "ok" if replies else "unavailable"
    except Exception:  # noqa: BLE001
        checks["worker"] = "unavailable"
    ok = checks["database"] == "ok" and checks["redis"] == "ok"
    from fastapi.responses import JSONResponse

    return JSONResponse(
        {"status": "ok" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503
    )


@router.get("/settings/capabilities")
def capabilities(_: CurrentUser = Depends(get_current_user)):
    """What this deployment can do. Never returns secrets — only whether a provider is configured."""
    s = get_settings()
    llm = get_llm()
    provider, model, dim = default_embedding()
    return {
        "llm": {
            "active_provider": llm.provider if llm else None,
            "active_model": llm.model if llm else None,
            "mode": "llm" if llm else "extractive",
            "providers": available_providers(),
        },
        "embeddings": {"provider": provider, "model": model, "dim": dim, "device": s.embedding_device},
        "reranker": {"provider": s.reranker_provider, "model": s.reranker_model},
        "ocr": {"available": ocr_available(), "engine": "tesseract" if shutil.which("tesseract") else None},
        "upload": {"max_mb": s.max_upload_mb, "types": sorted(set(SUPPORTED))},
        "observability": {
            "langsmith": bool(s.langsmith_api_key),
            "otel": bool(s.otel_exporter_otlp_endpoint),
        },
        "demo_mode": s.demo_mode_enabled,
        "storage": s.storage_backend,
    }
