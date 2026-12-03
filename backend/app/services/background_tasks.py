from uuid import UUID

from sqlalchemy.orm import Session

from app.models.background_task import BackgroundTask
from app.models.extraction_job import ExtractionJob


def enqueue_report_extraction(
    db: Session, extraction_job: ExtractionJob, *, max_attempts: int = 3
) -> BackgroundTask:
    # Assign the ORM-generated UUID before copying it to the queue row.
    db.flush()
    task = BackgroundTask(
        task_type="REPORT_EXTRACTION",
        extraction_job_id=extraction_job.id,
        max_attempts=max_attempts,
    )
    db.add(task)
    return task


def enqueue_hnx_sync(
    db: Session,
    *,
    company_id: UUID,
    source_id: UUID,
    fiscal_year: int,
    market_code: str,
    max_attempts: int = 3,
) -> BackgroundTask:
    task = BackgroundTask(
        task_type="HNX_SYNC",
        company_profile_id=company_id,
        data_source_id=source_id,
        fiscal_year=fiscal_year,
        market_code=market_code,
        max_attempts=max_attempts,
    )
    db.add(task)
    return task
