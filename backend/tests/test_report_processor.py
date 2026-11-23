from datetime import date
from decimal import Decimal

import app.models
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.company_profile import CompanyProfile
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.statement_item import StatementItem
from app.models.user import User
from app.schemas.llm_extraction import (
    FinancialExtractionResult,
    FinancialItemCandidate,
)
from app.services import report_processor


@pytest.fixture
def processor_db(monkeypatch, tmp_path):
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

        company = CompanyProfile(
            name="Processor Test Company",
            scope="PRIVATE",
            owner_user_id=owner.id,
        )
        db.add(company)
        db.flush()

        report = FinancialReport(
            company_profile_id=company.id,
            uploaded_by_user_id=owner.id,
            data_source_id=None,
            origin="USER_UPLOAD",
            report_type="ANNUAL",
            statement_scope="CONSOLIDATED",
            fiscal_year=2024,
            fiscal_quarter=None,
            period_start=date(2024, 1, 1),
            period_end=date(2024, 12, 31),
            currency="VND",
            original_filename="processor-test.pdf",
            storage_key="private_reports/processor-test.pdf",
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

    fake_pdf = tmp_path / "processor-test.pdf"
    fake_pdf.write_bytes(b"fake pdf content")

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
        "_resolve_pdf_path",
        lambda storage_key: fake_pdf,
    )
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
        lambda pdf_path, source_pages: fake_extraction_result,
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