from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # Đăng ký tất cả model với Base.metadata
from app.db.base import Base
from app.models.company_profile import CompanyProfile
from app.models.data_quality_issue import DataQualityIssue
from app.models.data_source import DataSource
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.sync_run import SyncRun
from app.services import data_sync_service, file_storage
from app.services.data_source_adapter import FetchedFinancialReport


class FakeFinancialDataSourceAdapter:
    def __init__(self, reports):
        self.reports = reports
        self.last_request = None

    def fetch_reports(self, *, ticker_symbol: str, fiscal_year: int):
        self.last_request = (ticker_symbol, fiscal_year)
        return self.reports


@pytest.fixture
def sync_context(tmp_path, monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    TestingSession = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )
    db = TestingSession()

    # Chuyển file thử nghiệm vào thư mục tạm pytest.
    monkeypatch.setattr(file_storage, "SHARED_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(data_sync_service, "SHARED_STORAGE_DIR", tmp_path)

    company = CompanyProfile(
        name="FinSight Test Company",
        ticker_symbol="FST",
        scope="SHARED",
        owner_user_id=None,
    )
    source = DataSource(
        source_code="TEST_SOURCE",
        name="Test financial data source",
        source_type="API",
        base_url="https://example.test",
        is_active=True,
    )
    db.add_all([company, source])
    db.commit()

    yield db, company, source, tmp_path

    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def make_report(
    *,
    ticker_symbol="FST",
    source_code="TEST_SOURCE",
    fiscal_year=2024,
    statement_scope="CONSOLIDATED",
    source_url="https://example.test/reports/fst-2024.pdf",
    content=b"%PDF-1.7\nfake test PDF",
):
    return FetchedFinancialReport(
        source_code=source_code,
        ticker_symbol=ticker_symbol,
        report_type="ANNUAL",
        statement_scope=statement_scope,
        fiscal_year=fiscal_year,
        fiscal_quarter=None,
        period_start=date(2024, 1, 1),
        period_end=date(2024, 12, 31),
        currency="VND",
        original_filename="fst-annual-2024.pdf",
        source_url=source_url,
        content=content,
    )


def test_sync_saves_external_report_and_queues_extraction(
    sync_context,
):
    db, company, source, storage_dir = sync_context
    adapter = FakeFinancialDataSourceAdapter([make_report()])

    outcome = data_sync_service.sync_company_reports(
        db,
        company=company,
        source=source,
        adapter=adapter,
        fiscal_year=2024,
    )

    assert outcome.status == "COMPLETED"
    assert len(outcome.report_ids) == 1
    assert adapter.last_request == ("FST", 2024)

    run = db.get(SyncRun, outcome.sync_run_id)
    assert run.status == "COMPLETED"
    assert run.records_fetched == 1
    assert run.records_accepted == 1
    assert run.records_rejected == 0
    assert run.finished_at is not None

    report = db.get(FinancialReport, outcome.report_ids[0])
    assert report.origin == "EXTERNAL"
    assert report.company_profile_id == company.id
    assert report.data_source_id == source.id
    assert report.uploaded_by_user_id is None
    assert report.statement_scope == "CONSOLIDATED"
    assert report.fiscal_year == 2024
    assert report.currency == "VND"
    assert report.source_url == "https://example.test/reports/fst-2024.pdf"

    job = db.scalar(
        select(ExtractionJob).where(
            ExtractionJob.report_id == report.id
        )
    )
    assert job is not None
    assert job.status == "QUEUED"

    stored_pdf = storage_dir / Path(report.storage_key).name
    assert stored_pdf.exists()
    assert stored_pdf.read_bytes() == b"%PDF-1.7\nfake test PDF"


def test_sync_rejects_report_for_different_ticker(sync_context):
    db, company, source, storage_dir = sync_context
    adapter = FakeFinancialDataSourceAdapter(
        [make_report(ticker_symbol="OTHER")]
    )

    outcome = data_sync_service.sync_company_reports(
        db,
        company=company,
        source=source,
        adapter=adapter,
        fiscal_year=2024,
    )

    assert outcome.status == "FAILED"
    assert outcome.report_ids == ()

    run = db.get(SyncRun, outcome.sync_run_id)
    assert run.records_fetched == 1
    assert run.records_accepted == 0
    assert run.records_rejected == 1

    assert db.scalar(select(FinancialReport.id)) is None
    assert db.scalar(select(ExtractionJob.id)) is None
    assert list(storage_dir.iterdir()) == []

    issue = db.scalar(select(DataQualityIssue))
    assert issue is not None
    assert issue.sync_run_id == run.id
    assert issue.issue_code == "INVALID_EXTERNAL_REPORT"
    assert issue.status == "OPEN"


def test_sync_marks_run_partial_when_some_reports_are_rejected(
    sync_context,
):
    db, company, source, storage_dir = sync_context
    valid_report = make_report(
        source_url="https://example.test/reports/fst-valid.pdf"
    )
    invalid_report = make_report(
        ticker_symbol="WRONG",
        source_url="https://example.test/reports/wrong-company.pdf",
    )
    adapter = FakeFinancialDataSourceAdapter(
        [valid_report, invalid_report]
    )

    outcome = data_sync_service.sync_company_reports(
        db,
        company=company,
        source=source,
        adapter=adapter,
        fiscal_year=2024,
    )

    assert outcome.status == "PARTIAL"
    assert len(outcome.report_ids) == 1

    run = db.get(SyncRun, outcome.sync_run_id)
    assert run.records_fetched == 2
    assert run.records_accepted == 1
    assert run.records_rejected == 1

    reports = db.scalars(select(FinancialReport)).all()
    assert len(reports) == 1

    jobs = db.scalars(select(ExtractionJob)).all()
    assert len(jobs) == 1
    assert jobs[0].status == "QUEUED"

    issues = db.scalars(select(DataQualityIssue)).all()
    assert len(issues) == 1
    assert issues[0].issue_code == "INVALID_EXTERNAL_REPORT"

    # Chỉ PDF hợp lệ được lưu.
    assert len(list(storage_dir.iterdir())) == 1


def test_sync_rejects_duplicate_source_url(sync_context):
    db, company, source, storage_dir = sync_context
    report_data = make_report()
    adapter = FakeFinancialDataSourceAdapter([report_data])

    first_outcome = data_sync_service.sync_company_reports(
        db,
        company=company,
        source=source,
        adapter=adapter,
        fiscal_year=2024,
    )
    second_outcome = data_sync_service.sync_company_reports(
        db,
        company=company,
        source=source,
        adapter=adapter,
        fiscal_year=2024,
    )

    assert first_outcome.status == "COMPLETED"
    assert len(first_outcome.report_ids) == 1

    # Lượt hai không tạo thêm report vì URL nguồn đã tồn tại.
    assert second_outcome.status == "FAILED"
    assert second_outcome.report_ids == ()

    reports = db.scalars(select(FinancialReport)).all()
    assert len(reports) == 1

    jobs = db.scalars(select(ExtractionJob)).all()
    assert len(jobs) == 1

    second_run = db.get(SyncRun, second_outcome.sync_run_id)
    assert second_run.records_fetched == 1
    assert second_run.records_accepted == 0
    assert second_run.records_rejected == 1

    issues = db.scalars(select(DataQualityIssue)).all()
    assert len(issues) == 1
    assert issues[0].issue_code == "DUPLICATE_EXTERNAL_REPORT"

    # Không lưu thêm một bản PDF cho URL trùng.
    assert len(list(storage_dir.iterdir())) == 1