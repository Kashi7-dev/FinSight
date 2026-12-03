from datetime import datetime, timedelta, timezone
from uuid import UUID
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

import app.models  # noqa: F401
from app.api.dependencies import get_current_user
from app.db.dependencies import get_db
from app.db.base import Base
from app.main import app
from app.models.background_task import BackgroundTask
from app.models.company_profile import CompanyProfile
from app.models.data_source import DataSource
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.user import User
from app.services.background_tasks import enqueue_hnx_sync, enqueue_report_extraction
from app.services.llm_extraction_service import GeminiExtractionError
from app.workers.job_worker import run_one_job
from app.workers import job_worker


@pytest.fixture
def queue_db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        user = User(role="USER")
        db.add(user)
        db.flush()
        company = CompanyProfile(name="Queue Test Co", ticker_symbol="QTC", scope="PRIVATE", owner=user)
        db.add(company)
        db.flush()
        report = FinancialReport(
            company_profile_id=company.id,
            uploaded_by_user_id=user.id,
            origin="USER_UPLOAD",
            report_type="ANNUAL",
            statement_scope="CONSOLIDATED",
            fiscal_year=2025,
            fiscal_quarter=None,
            period_start=None,
            period_end=None,
            currency="VND",
            storage_key="reports/test.pdf",
            status="UPLOADED",
        )
        db.add(report)
        db.flush()
        job = ExtractionJob(report_id=report.id, status="QUEUED", attempt_number=1)
        db.add(job)
        db.flush()
        enqueue_report_extraction(db, job)
        db.commit()
        ids = (company.id, user.id, report.id, job.id)
    yield factory, ids
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_worker_completes_durable_extraction_task(queue_db):
    factory, (_, _, _, job_id) = queue_db

    def extract(report_id):
        with factory() as db:
            job = db.get(ExtractionJob, job_id)
            assert job.report_id == report_id
            job.status = "REVIEW_REQUIRED"
            db.commit()

    assert run_one_job(factory, extraction_executor=extract, retry_delay_base_seconds=0)
    with factory() as db:
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.extraction_job_id == job_id))
        job = db.get(ExtractionJob, job_id)
        assert task.status == "COMPLETED"
        assert task.attempt_count == 1
        assert job.status == "REVIEW_REQUIRED"


def test_worker_retries_failure_then_completes(queue_db):
    factory, (_, _, _, job_id) = queue_db
    calls = 0

    def flaky_extract(_report_id):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TimeoutError("temporary OCR service timeout")
        with factory() as db:
            db.get(ExtractionJob, job_id).status = "REVIEW_REQUIRED"
            db.commit()

    assert run_one_job(factory, extraction_executor=flaky_extract, retry_delay_base_seconds=0)
    with factory() as db:
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.extraction_job_id == job_id))
        assert task.status == "QUEUED"
        assert "TimeoutError" in task.last_error
    assert run_one_job(factory, extraction_executor=flaky_extract, retry_delay_base_seconds=0)
    with factory() as db:
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.extraction_job_id == job_id))
        assert task.status == "COMPLETED"
        assert task.attempt_count == 2


def test_worker_marks_task_failed_after_max_attempts(queue_db):
    factory, (_, _, _, job_id) = queue_db
    with factory() as db:
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.extraction_job_id == job_id))
        task.max_attempts = 1
        db.commit()

    assert run_one_job(factory, extraction_executor=lambda _: (_ for _ in ()).throw(ValueError("bad PDF")))
    with factory() as db:
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.extraction_job_id == job_id))
        job = db.get(ExtractionJob, job_id)
        assert task.status == "FAILED"
        assert task.attempt_count == 1
        assert job.status == "FAILED"


def test_worker_recovers_stale_processing_task(queue_db):
    factory, (_, _, _, job_id) = queue_db
    with factory() as db:
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.extraction_job_id == job_id))
        task.status = "PROCESSING"
        task.attempt_count = 1
        task.locked_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        db.get(ExtractionJob, job_id).status = "PROCESSING"
        db.commit()

    def extract(_report_id):
        with factory() as db:
            db.get(ExtractionJob, job_id).status = "REVIEW_REQUIRED"
            db.commit()

    assert run_one_job(factory, extraction_executor=extract, lease_seconds=30)
    with factory() as db:
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.extraction_job_id == job_id))
        assert task.status == "COMPLETED"
        assert task.attempt_count == 2


def test_worker_does_not_repeat_extraction_committed_before_worker_stopped(queue_db):
    factory, (_, _, _, job_id) = queue_db
    with factory() as db:
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.extraction_job_id == job_id))
        task.status = "PROCESSING"
        task.attempt_count = 1
        task.locked_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        db.get(ExtractionJob, job_id).status = "REVIEW_REQUIRED"
        db.commit()

    called = False

    def should_not_run(_report_id):
        nonlocal called
        called = True

    assert not run_one_job(factory, extraction_executor=should_not_run, lease_seconds=30)
    with factory() as db:
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.extraction_job_id == job_id))
        assert task.status == "COMPLETED"
    assert called is False


def test_enqueue_hnx_sync_persists_request(queue_db):
    factory, (company_id, _, _, _) = queue_db
    with factory() as db:
        source = DataSource(
            source_code="HNX", name="Hanoi Stock Exchange", source_type="PUBLICATION",
            base_url="https://www.hnx.vn", is_active=True,
        )
        db.add(source)
        db.flush()
        task = enqueue_hnx_sync(
            db, company_id=company_id, source_id=source.id,
            fiscal_year=2026, market_code="UC",
        )
        db.commit()
        stored = db.get(BackgroundTask, task.id)
        assert stored.status == "QUEUED"
        assert stored.task_type == "HNX_SYNC"
        assert stored.fiscal_year == 2026
        assert stored.market_code == "UC"


def test_admin_sync_endpoint_persists_task_before_returning_accepted(queue_db):
    factory, _ = queue_db
    with factory() as db:
        company = CompanyProfile(name="Shared Queue Co", ticker_symbol="SQC", scope="SHARED")
        source = DataSource(
            source_code="HNX", name="Hanoi Stock Exchange", source_type="PUBLICATION",
            base_url="https://www.hnx.vn", is_active=True,
        )
        db.add_all([company, source])
        db.commit()
        company_id = company.id

    def override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: User(role="ADMIN")
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/admin/companies/{company_id}/sync",
                json={"fiscal_year": 2026, "market_code": "UC"},
            )
            listed = client.get("/api/v1/admin/background-tasks")
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 202
    payload = response.json()
    assert payload["status"] == "QUEUED"
    with factory() as db:
        task = db.get(BackgroundTask, UUID(payload["id"]))
        assert task is not None
        assert task.company_profile_id == company_id
    assert listed.status_code == 200
    assert any(item["id"] == payload["id"] for item in listed.json())


def test_worker_executes_queued_hnx_sync(queue_db, monkeypatch):
    factory, (_, _, _, existing_job_id) = queue_db
    with factory() as db:
        # The shared fixture's upload job is unrelated to this HNX sync test.
        db.get(ExtractionJob, existing_job_id).status = "REVIEW_REQUIRED"
        existing_task = db.scalar(
            select(BackgroundTask).where(BackgroundTask.extraction_job_id == existing_job_id)
        )
        existing_task.status = "COMPLETED"
        company = CompanyProfile(name="Worker Shared Co", ticker_symbol="WSC", scope="SHARED")
        source = DataSource(
            source_code="HNX", name="Hanoi Stock Exchange", source_type="PUBLICATION",
            base_url="https://www.hnx.vn", is_active=True,
        )
        db.add_all([company, source])
        db.flush()
        task = enqueue_hnx_sync(
            db, company_id=company.id, source_id=source.id,
            fiscal_year=2026, market_code="UC",
        )
        db.flush()
        task_id = task.id
        db.commit()

    captured = {}
    monkeypatch.setattr(job_worker, "HnxFinancialDataSourceAdapter", lambda **kwargs: kwargs)

    def fake_sync(db, *, company, source, adapter, fiscal_year):
        captured.update(ticker=company.ticker_symbol, source=source.source_code,
                        market=adapter["market_code"], year=fiscal_year)
        return SimpleNamespace(sync_run_id=UUID(int=0), status="COMPLETED", report_ids=())

    monkeypatch.setattr(job_worker, "sync_company_reports", fake_sync)
    assert run_one_job(factory, retry_delay_base_seconds=0)
    with factory() as db:
        task = db.get(BackgroundTask, task_id)
        assert task.status == "COMPLETED"
    assert captured == {"ticker": "WSC", "source": "HNX", "market": "UC", "year": 2026}


@pytest.mark.parametrize(("code", "delay_seconds"), [(429, 60), (503, 30), (403, None)])
def test_worker_schedules_provider_errors_without_blocking_queue(queue_db, monkeypatch, code, delay_seconds):
    factory, (_, _, report_id, job_id) = queue_db
    message = f"Gemini HTTP {code}"

    def extract(target_id, *, raise_gemini_error):
        assert target_id == report_id
        assert raise_gemini_error
        raise GeminiExtractionError(message, status_code=code)

    monkeypatch.setattr(job_worker, "process_pdf_report", extract)
    started = datetime.now(timezone.utc)
    assert run_one_job(factory)

    with factory() as db:
        task = db.scalar(select(BackgroundTask).where(BackgroundTask.extraction_job_id == job_id))
        job = db.get(ExtractionJob, job_id)
        assert task.locked_at is None
        assert task.attempt_count == 1
        assert job.error_message == message
        if delay_seconds is None:
            assert task.status == job.status == "FAILED"
        else:
            assert task.status == job.status == "QUEUED"
            assert task.available_at.replace(tzinfo=timezone.utc) >= started + timedelta(seconds=delay_seconds)

    assert not run_one_job(factory)
