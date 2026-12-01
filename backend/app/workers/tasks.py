from __future__ import annotations

import logging
import uuid

from app.workers.celery_app import celery

log = logging.getLogger("documind.tasks")


@celery.task(name="app.workers.tasks.process_document", bind=True, acks_late=True)
def process_document(self, job_id: str) -> None:
    from app.ai.ingestion.pipeline import run_ingestion

    run_ingestion(uuid.UUID(job_id))


@celery.task(name="app.workers.tasks.run_agent", bind=True, acks_late=True)
def run_agent(self, run_id: str) -> None:
    from app.services.agents import execute_run

    execute_run(uuid.UUID(run_id))


@celery.task(name="app.workers.tasks.run_evaluation", bind=True, acks_late=True)
def run_evaluation(self, run_id: str) -> None:
    from app.ai.evaluation.runner import execute_evaluation

    execute_evaluation(uuid.UUID(run_id))


@celery.task(name="app.workers.tasks.generate_report", bind=True, acks_late=True)
def generate_report(self, report_id: str, section_id: str | None = None) -> None:
    from app.services.reports import execute_report

    execute_report(uuid.UUID(report_id), uuid.UUID(section_id) if section_id else None)


@celery.task(name="app.workers.tasks.purge_expired")
def purge_expired() -> dict:
    from app.services.retention import purge_expired as run

    return run()
