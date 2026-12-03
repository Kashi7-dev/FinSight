"""Database-backed worker for HNX synchronization and PDF extraction."""

import argparse
import logging
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import literal, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import SessionLocal
from app.models.background_task import BackgroundTask
from app.models.company_profile import CompanyProfile
from app.models.data_source import DataSource
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.sync_run import SyncRun
from app.services.background_tasks import enqueue_report_extraction
from app.services.vnstock_sync_service import VnstockConfigurationError, sync_vnstock_reports
from app.services.data_sync_service import sync_company_reports
from app.services.hnx_data_source_adapter import HnxFinancialDataSourceAdapter
from app.services.llm_extraction_service import GeminiExtractionError
from app.services.report_processor import process_pdf_report
from app.services import ocr_service

logger = logging.getLogger("finsight.worker")


def _fail_extraction(db: Session, task: BackgroundTask, message: str) -> None:
    if task.extraction_job_id is None:
        return
    job = db.get(ExtractionJob, task.extraction_job_id)
    if job is not None:
        if job.status != "FAILED" or not job.error_message:
            job.error_message = message[:2000]
        job.status = "FAILED"
        job.finished_at = datetime.now(timezone.utc)
        report = db.get(FinancialReport, job.report_id)
        if report is not None:
            report.status = "FAILED"


def _recover_expired_leases(db: Session, lease_seconds: int) -> None:
    now = datetime.now(timezone.utc)
    expired = list(db.scalars(
        select(BackgroundTask).where(
            BackgroundTask.status == "PROCESSING",
            or_(
                BackgroundTask.locked_at.is_(None),
                BackgroundTask.locked_at < now - timedelta(seconds=lease_seconds),
            ),
        ).with_for_update(skip_locked=True)
    ))
    for task in expired:
        if task.extraction_job_id:
            job = db.get(ExtractionJob, task.extraction_job_id)
            if job is not None and job.status in {"REVIEW_REQUIRED", "COMPLETED"}:
                # The worker may have stopped after extraction committed but before
                # it marked the queue entry complete.
                task.status = "COMPLETED"
                task.finished_at = now
                task.locked_at = None
                task.last_error = None
                continue
        if task.attempt_count >= task.max_attempts:
            task.status = "FAILED"
            task.finished_at = now
            task.last_error = "Worker lease expired after the final attempt."
            _fail_extraction(db, task, task.last_error)
        else:
            task.status = "QUEUED"
            task.available_at = now
            task.locked_at = None
            task.last_error = "Previous worker stopped before completing the task."
            if task.extraction_job_id:
                job = db.get(ExtractionJob, task.extraction_job_id)
                if job is not None and job.status in {"PROCESSING", "FAILED"}:
                    job.status = "QUEUED"
                    job.started_at = None
                    job.attempt_number += 1
                    report = db.get(FinancialReport, job.report_id)
                    if report is not None:
                        report.status = "UPLOADED"
    db.flush()


def _claim_one(session_factory: sessionmaker, lease_seconds: int) -> UUID | None:
    with session_factory() as db:
        _recover_expired_leases(db, lease_seconds)
        now = datetime.now(timezone.utc)
        task = db.scalar(
            select(BackgroundTask)
            .where(BackgroundTask.status == "QUEUED", BackgroundTask.available_at <= now)
            .order_by(BackgroundTask.created_at, BackgroundTask.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if task is None:
            db.commit()
            return None
        task.status = "PROCESSING"
        task.attempt_count += 1
        task.locked_at = now
        task.last_error = None
        if task.extraction_job_id:
            job = db.get(ExtractionJob, task.extraction_job_id)
            if job is not None:
                job.status = "PROCESSING"
                job.started_at = now
                job.error_message = None
        db.commit()
        return task.id


def _execute_task(task_id: UUID, session_factory: sessionmaker, extraction_executor) -> None:
    with session_factory() as db:
        task = db.get(BackgroundTask, task_id)
        if task is None:
            raise RuntimeError("Claimed background task disappeared.")
        kind, job_id = task.task_type, task.extraction_job_id
        company_id, source_id = task.company_profile_id, task.data_source_id
        fiscal_year, market_code = task.fiscal_year, task.market_code
        ticker_symbol = task.ticker_symbol

    if kind == "REPORT_EXTRACTION":
        if job_id is None:
            raise RuntimeError("Extraction task has no extraction job.")
        with session_factory() as db:
            job = db.get(ExtractionJob, job_id)
            if job is None:
                raise RuntimeError("Extraction job was deleted.")
            report_id = job.report_id
        if extraction_executor is None:
            process_pdf_report(report_id, raise_gemini_error=True)
        else:
            extraction_executor(report_id)
        with session_factory() as db:
            job = db.get(ExtractionJob, job_id)
            if job is None or job.status == "FAILED":
                raise RuntimeError((job.error_message if job else None) or "Report extraction failed.")
            if job.status not in {"REVIEW_REQUIRED", "COMPLETED"}:
                raise RuntimeError(f"Unexpected extraction status: {job.status}")
        return

    expected_source = {"HNX_SYNC": "HNX", "VNSTOCK_SYNC": "VNSTOCK"}.get(kind)
    if expected_source is None or source_id is None or fiscal_year is None:
        raise RuntimeError("Sync task is missing required input.")
    with session_factory() as db:
        company = db.get(CompanyProfile, company_id) if company_id else None
        source = db.get(DataSource, source_id)
        if source is None or not source.is_active or source.source_code != expected_source:
            raise RuntimeError(f"{expected_source} data source is inactive or missing.")
        if kind == "VNSTOCK_SYNC" and company is None and company_id is None and ticker_symbol:
            sync_vnstock_reports(db, None, source, fiscal_year, ticker_symbol=ticker_symbol, task_id=task_id)
            return
        if company is None or company.scope != "SHARED":
            raise RuntimeError("Shared company no longer exists.")
        if kind == "VNSTOCK_SYNC":
            sync_vnstock_reports(db, company, source, fiscal_year)
            return
        if market_code is None:
            raise RuntimeError("HNX sync task is missing its market code.")
        outcome = sync_company_reports(
            db, company=company, source=source,
            adapter=HnxFinancialDataSourceAdapter(market_code=market_code),
            fiscal_year=fiscal_year,
        )
        run = db.get(SyncRun, outcome.sync_run_id)
        if outcome.status == "FAILED" and run and run.error_message:
            raise RuntimeError(run.error_message)
        for report_id in outcome.report_ids:
            job = db.scalar(select(ExtractionJob).where(ExtractionJob.report_id == report_id))
            if job is not None:
                enqueue_report_extraction(db, job)
        db.commit()


def _finish_task(
    task_id: UUID, session_factory: sessionmaker, error: Exception | None,
    retry_delay_base_seconds: float,
) -> None:
    now = datetime.now(timezone.utc)
    with session_factory() as db:
        task = db.get(BackgroundTask, task_id)
        if task is None:
            return
        task.locked_at = None
        if error is None:
            task.status = "COMPLETED"
            task.finished_at = now
            task.last_error = None
            db.commit()
            return
        gemini_error = error if isinstance(error, GeminiExtractionError) else None
        status_code = gemini_error.status_code if gemini_error else None
        expected_error = isinstance(error, (GeminiExtractionError, ocr_service.PdfExtractionError, VnstockConfigurationError))
        task.last_error = (str(error) if expected_error else f"{type(error).__name__}: {error}")[:4000]
        permanent_pdf_error = isinstance(error, ocr_service.PdfExtractionError) and not error.retryable
        permanent_error = (
            isinstance(error, VnstockConfigurationError)
            or permanent_pdf_error or status_code in (400, 401, 402, 403, 404)
        )
        if task.attempt_count < task.max_attempts and not permanent_error:
            task.status = "QUEUED"
            base_delay = max(retry_delay_base_seconds, {429: 60, 503: 30}.get(status_code, 0))
            delay = max(base_delay * (2 ** max(task.attempt_count - 1, 0)),
                        (gemini_error.retry_after or 0) if gemini_error else 0)
            task.available_at = now + timedelta(seconds=delay)
            if task.extraction_job_id:
                job = db.get(ExtractionJob, task.extraction_job_id)
                if job is not None:
                    job.status = "QUEUED"
                    job.attempt_number += 1
                    job.error_message = task.last_error[:2000]
                    job.finished_at = None
                    report = db.get(FinancialReport, job.report_id)
                    if report is not None:
                        report.status = "UPLOADED"
        else:
            task.status = "FAILED"
            task.finished_at = now
            _fail_extraction(db, task, task.last_error)
        db.commit()


def reconcile_queued_extractions(session_factory: sessionmaker = SessionLocal) -> int:
    """Recover queued extraction records created before the durable queue existed."""
    with session_factory() as db:
        jobs = list(db.scalars(
            select(ExtractionJob).where(
                ExtractionJob.status == "QUEUED",
                ~select(BackgroundTask.id)
                .where(BackgroundTask.extraction_job_id == ExtractionJob.id).exists(),
            )
        ))
        for job in jobs:
            enqueue_report_extraction(db, job)
        db.commit()
        return len(jobs)


def run_one_job(
    session_factory: sessionmaker = SessionLocal, *,
    extraction_executor=None, lease_seconds: int = 1800,
    retry_delay_base_seconds: float = 5.0,
) -> bool:
    reconcile_queued_extractions(session_factory)
    task_id = _claim_one(session_factory, lease_seconds)
    if task_id is None:
        return False
    error = None
    try:
        _execute_task(task_id, session_factory, extraction_executor)
    except Exception as exc:
        error = exc
        if isinstance(exc, (GeminiExtractionError, ocr_service.PdfExtractionError, VnstockConfigurationError)):
            logger.warning("Background task %s stopped: %s", task_id, exc)
        else:
            logger.exception("Background task failed: %s", task_id)
    _finish_task(task_id, session_factory, error, retry_delay_base_seconds)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="FinSight durable background worker")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Process one task and exit")
    mode.add_argument("--check", action="store_true", help="Check the local worker configuration without claiming a task")
    parser.add_argument("--poll-interval", type=float, default=2.0)
    parser.add_argument("--lease-seconds", type=int, default=1800)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    logger.info(
        "FinSight worker: pid=%s ocr=pdfium-memory ocr_module=%s dpi=%s tesseract_workers=%s gemini_retries=queue",
        os.getpid(),
        ocr_service.__file__,
        ocr_service.OCR_DPI,
        ocr_service.OCR_MAX_WORKERS,
    )
    if args.check:
        try:
            with SessionLocal() as db:
                db.scalar(select(literal(1)))
            languages = subprocess.run(
                [ocr_service.pytesseract.pytesseract.tesseract_cmd, "--list-langs"],
                check=True, capture_output=True, text=True, timeout=15,
            ).stdout.splitlines()
            if not {"vie", "eng"}.issubset(set(languages)):
                raise RuntimeError("Tesseract must have both vie and eng installed.")
        except RuntimeError as exc:
            logger.error("Worker check failed: %s", exc)
            raise SystemExit(1) from None
        except Exception as exc:
            logger.error("Worker check failed (%s).", type(exc).__name__)
            raise SystemExit(1) from None
        logger.info(
            "PostgreSQL and Tesseract OK. Gemini model=%s api_key_configured=%s",
            os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
            bool(os.getenv("GEMINI_API_KEY")),
        )
        return
    if args.once:
        run_one_job(lease_seconds=args.lease_seconds)
        return
    logger.info("FinSight worker started")
    while True:
        if not run_one_job(lease_seconds=args.lease_seconds):
            time.sleep(max(0.1, args.poll_interval))


if __name__ == "__main__":
    main()
