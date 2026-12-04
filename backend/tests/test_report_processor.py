from datetime import date
from decimal import Decimal

import app.models
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.company_profile import CompanyProfile
from app.models.data_source import DataSource
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.statement_item import StatementItem
from app.models.user import User
from app.schemas.llm_extraction import (
    FinancialExtractionResult,
    FinancialItemCandidate,
)
from app.services import report_processor


@pytest.fixture(params=["private", "shared"], ids=["private-report", "shared-report"])
def processor_db(monkeypatch, tmp_path, request):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    TestSession = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )

    with TestSession() as db:
        owner = User()
        db.add(owner)
        db.flush()

        is_shared = request.param == "shared"
        company = CompanyProfile(
            name="Processor Test Company",
            ticker_symbol="PTC" if is_shared else None,
            scope="SHARED" if is_shared else "PRIVATE",
            owner_user_id=None if is_shared else owner.id,
        )
        db.add(company)
        db.flush()

        source = None
        if is_shared:
            source = DataSource(
                source_code="HNX",
                name="Hanoi Stock Exchange",
                source_type="SCRAPER",
                base_url="https://www.hnx.vn",
                is_active=True,
            )
            db.add(source)
            db.flush()

        report = FinancialReport(
            company_profile_id=company.id,
            uploaded_by_user_id=None if is_shared else owner.id,
            data_source_id=source.id if source is not None else None,
            origin="EXTERNAL" if is_shared else "USER_UPLOAD",
            report_type="ANNUAL",
            statement_scope="CONSOLIDATED",
            fiscal_year=2024,
            fiscal_quarter=None,
            period_start=date(2024, 1, 1),
            period_end=date(2024, 12, 31),
            currency="VND",
            original_filename="processor-test.pdf",
            storage_key=(
                "storage/shared_reports/processor-test.pdf"
                if is_shared
                else "private_reports/processor-test.pdf"
            ),
            status="UPLOADED",
        )
        db.add(report)
        db.flush()

        job = ExtractionJob(
            report_id=report.id,
            status="QUEUED",
            attempt_number=1,
        )
        db.add(job)
        db.commit()

        report_id = report.id

    fake_pdf = (
        tmp_path / "storage" / "shared_reports" / "processor-test.pdf"
        if request.param == "shared"
        else tmp_path / "private_reports" / "processor-test.pdf"
    )
    fake_pdf.parent.mkdir(parents=True, exist_ok=True)
    fake_pdf.write_bytes(b"fake pdf content")
    monkeypatch.setattr(report_processor, "BACKEND_DIR", tmp_path)
    monkeypatch.setattr(
        report_processor,
        "PRIVATE_REPORTS_DIR",
        tmp_path / "private_reports",
    )

    candidate = FinancialItemCandidate(
        statement_type="BALANCE_SHEET",
        period_end=date(2024, 12, 31),
        item_code="100",
        normalized_code=None,
        raw_label="Tài sản ngắn hạn",
        raw_value_text="1,000",
        value=Decimal("1000"),
        unit="VND",
        value_status="PRESENT",
        source_page=7,
        evidence="Tài sản ngắn hạn",
        confidence=0.99,
    )
    fake_extraction_result = FinancialExtractionResult(
        items=[candidate],
        warnings=[],
    )

    monkeypatch.setattr(report_processor, "SessionLocal", TestSession)
    monkeypatch.setattr(
        report_processor,
        "extract_pdf_pages_with_ocr",
        lambda pdf_path: [
            {"page_number": 7, "text": "Tài sản ngắn hạn"}
        ],
    )
    monkeypatch.setattr(
        report_processor,
        "detect_financial_statement_pages",
        lambda pages: {
            "BALANCE_SHEET": [7],
            "INCOME_STATEMENT": [],
            "CASH_FLOW": [],
        },
    )
    monkeypatch.setattr(
        report_processor,
        "extract_financial_items_from_pdf",
        lambda pdf_path, source_pages, *, expected_statement_type=None: fake_extraction_result,
    )

    yield TestSession, report_id

    Base.metadata.drop_all(engine)
    engine.dispose()


def test_processor_assigns_normalized_code_before_saving(processor_db):
    TestSession, report_id = processor_db

    report_processor.process_pdf_report(report_id)

    with TestSession() as db:
        item = db.scalar(
            select(StatementItem).where(
                StatementItem.report_id == report_id
            )
        )
        job = db.scalar(
            select(ExtractionJob).where(
                ExtractionJob.report_id == report_id
            )
        )

        assert item is not None
        assert item.raw_label == "Tài sản ngắn hạn"
        assert item.normalized_code == "CURRENT_ASSETS"
        assert item.review_status == "PENDING_REVIEW"
        assert job.status == "REVIEW_REQUIRED"

@pytest.mark.parametrize("failure", [None, "unavailable", "invalid-format"])
def test_processor_extracts_statement_groups_and_merges_results(processor_db, monkeypatch, failure):
    TestSession, report_id = processor_db
    statement_pages = {
        "BALANCE_SHEET": [7],
        "INCOME_STATEMENT": [8],
        "CASH_FLOW": [9],
    }
    monkeypatch.setattr(
        report_processor,
        "detect_financial_statement_pages",
        lambda pages: statement_pages,
    )
    calls = []
    delays = []
    monkeypatch.setattr(report_processor, "sleep", delays.append)
    labels = {
        "BALANCE_SHEET": ("Tài sản ngắn hạn", "100", 7),
        "INCOME_STATEMENT": ("Doanh thu thuần", "10", 8),
        "CASH_FLOW": ("Lưu chuyển tiền thuần từ hoạt động kinh doanh", "30", 9),
    }

    def fake_extract(pdf_path, source_pages, *, expected_statement_type=None):
        calls.append((expected_statement_type, tuple(source_pages)))
        if failure == "unavailable" and expected_statement_type == "CASH_FLOW" and len(calls) == 3:
            raise report_processor.GeminiExtractionError("Unavailable", status_code=503)
        if failure == "invalid-format" and len(calls) == 1:
            raise report_processor.GeminiExtractionFormatError("Invalid JSON")
        label, code, page_number = labels[expected_statement_type]
        candidate = FinancialItemCandidate(
            statement_type=expected_statement_type,
            period_end=date(2024, 12, 31),
            item_code=code,
            raw_label=label,
            raw_value_text="1,000",
            value=Decimal("1000"),
            unit="VND",
            value_status="PRESENT",
            source_page=page_number,
            evidence=label,
            confidence=0.99,
        )
        return FinancialExtractionResult(items=[candidate], warnings=[])

    monkeypatch.setattr(
        report_processor, "extract_financial_items_from_pdf", fake_extract
    )
    report_processor.process_pdf_report(report_id)

    with TestSession() as db:
        items = db.scalars(
            select(StatementItem).where(StatementItem.report_id == report_id)
        ).all()
        job = db.scalar(
            select(ExtractionJob).where(ExtractionJob.report_id == report_id)
        )
        assert {item.statement_type for item in items} == set(statement_pages)
        assert len(items) == 3
        assert job is not None and job.status == "REVIEW_REQUIRED"
    expected_calls = [
        ("BALANCE_SHEET", (7,)),
        ("INCOME_STATEMENT", (8,)),
        ("CASH_FLOW", (9,)),
    ]
    if failure == "unavailable":
        expected_calls.append(("CASH_FLOW", (9,)))
    elif failure == "invalid-format":
        expected_calls.insert(0, ("BALANCE_SHEET", (7,)))
    assert calls == expected_calls
    assert delays == ([30] if failure else [])


def test_statement_group_extraction_stops_after_provider_rate_limit(monkeypatch, tmp_path):
    def limited_extract(*args, expected_statement_type, **kwargs):
        assert expected_statement_type == "BALANCE_SHEET"
        raise report_processor.GeminiExtractionError("Rate limited", status_code=429)

    monkeypatch.setattr(report_processor, "extract_financial_items_from_pdf", limited_extract)
    with pytest.raises(report_processor.GeminiExtractionError, match="Rate limited"):
        report_processor._extract_statement_groups(
            tmp_path / "sample.pdf",
            {"BALANCE_SHEET": [1], "INCOME_STATEMENT": [2], "CASH_FLOW": [3]},
        )


@pytest.mark.parametrize("status", [429, 503, None])
def test_processor_falls_back_to_local_items_after_gemini_error(processor_db, monkeypatch, status):
    factory, report_id = processor_db
    monkeypatch.setattr(report_processor, "sleep", lambda seconds: None)
    candidate = FinancialItemCandidate(
        statement_type="BALANCE_SHEET", period_end=date(2024, 12, 31),
        item_code="100", normalized_code="CURRENT_ASSETS", raw_label="Local total", raw_value_text="1.000",
        value=1000, unit="VND", value_status="PRESENT", source_page=7, evidence="Local total 100 1.000",
    )
    monkeypatch.setenv("FINSIGHT_PDF_EXTRACTION_MODE", "auto")
    monkeypatch.setattr(report_processor, "extract_local_statement_items",
                        lambda *args, **kwargs: FinancialExtractionResult(items=[candidate]))
    def provider_failure(*args, **kwargs):
        raise report_processor.GeminiExtractionError("provider unavailable", status_code=status)
    monkeypatch.setattr(report_processor, "extract_financial_items_from_pdf", provider_failure)

    report_processor.process_pdf_report(report_id, raise_gemini_error=True)

    with factory() as db:
        item = db.scalar(select(StatementItem).where(StatementItem.report_id == report_id))
        job = db.scalar(select(ExtractionJob).where(ExtractionJob.report_id == report_id))
        assert job.status == "REVIEW_REQUIRED"
        assert "đối chiếu" in job.error_message
        assert item.review_status == "PENDING_REVIEW" and item.normalized_code == "CURRENT_ASSETS"
