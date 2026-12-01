from __future__ import annotations

from celery import Celery
from celery.signals import worker_process_init

from app.core.config import get_settings
from app.core.logging import configure_logging

_s = get_settings()

celery = Celery("documind", broker=_s.redis_url, backend=_s.redis_url, include=["app.workers.tasks"])
celery.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    result_expires=3600,
    task_acks_late=True,  # a crashed worker re-delivers the task
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,  # long tasks: don't hoard
    task_time_limit=60 * 60,
    task_soft_time_limit=55 * 60,
    task_always_eager=_s.celery_eager,
    task_eager_propagates=False,
    task_default_queue="default",
    task_routes={
        "app.workers.tasks.process_document": {"queue": "ingestion"},
        "app.workers.tasks.run_evaluation": {"queue": "ai"},
        "app.workers.tasks.run_agent": {"queue": "ai"},
        "app.workers.tasks.generate_report": {"queue": "ai"},
    },
    broker_connection_retry_on_startup=True,
    # Run with `celery -A app.workers.celery_app beat` (or `worker -B` for a single-node setup).
    beat_schedule={"retention-purge": {"task": "app.workers.tasks.purge_expired", "schedule": 24 * 3600}},
)
app = celery  # `celery -A app.workers.celery_app worker`


@worker_process_init.connect
def _init_worker(**_: object) -> None:
    configure_logging(_s.log_level, _s.log_json)
    # Dispose inherited DB connections after fork.
    from app.core.db import engine

    engine.dispose(close=False)
    from app.ai.embeddings.providers import warm_up_models

    warm_up_models()
