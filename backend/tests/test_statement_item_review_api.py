from datetime import date
from decimal import Decimal

import app.models  # Đăng ký các model trong Base.metadata.
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import get_current_user
from app.db.base import Base
from app.db.dependencies import get_db
from app.main import app
from app.models.company_profile import CompanyProfile
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.statement_item import StatementItem
from app.models.user import User


@pytest.fixture
def review_api():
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
        other_user = User()
        db.add_all([owner, other_user])
        db.flush()

        company = CompanyProfile(
            name="Test Company",
            ticker_symbol="TST",
            scope="PRIVATE",
            owner_user_id=owner.id,
        )
        other_company = CompanyProfile(
            name="Other Company",
            ticker_symbol="OTH",
            scope="PRIVATE",
            owner_user_id=other_user.id,
        )
        db.add_all([company, other_company])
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
            original_filename="test-report.pdf",
            storage_key="private_reports/test-report.pdf",
            status="UPLOADED",
        )
        other_report = FinancialReport(
            company_profile_id=other_company.id,
            uploaded_by_user_id=other_user.id,
            data_source_id=None,
            origin="USER_UPLOAD",
            report_type="ANNUAL",
            statement_scope="CONSOLIDATED",
            fiscal_year=2024,
            fiscal_quarter=None,
            period_start=date(2024, 1, 1),
            period_end=date(2024, 12, 31),
            currency="VND",
            original_filename="other-report.pdf",
            storage_key="private_reports/other-report.pdf",
            status="UPLOADED",
        )
        db.add_all([report, other_report])
        db.flush()

        job = ExtractionJob(
            report_id=report.id,
            status="REVIEW_REQUIRED",
            attempt_number=1,
        )

        item = StatementItem(
            report_id=report.id,
            statement_type="BALANCE_SHEET",
            period_end=date(2024, 12, 31),
            item_code="100",
            normalized_code=None,
            raw_label="Current assets",
            raw_value_text="1.000",
            value=Decimal("1000"),
            unit="VND",
            value_status="PRESENT",
            source_page=7,
            extraction_confidence=None,
            review_status="PENDING_REVIEW",
        )
        second_item = StatementItem(
            report_id=report.id,
            statement_type="BALANCE_SHEET",
            period_end=date(2024, 12, 31),
            item_code="110",
            normalized_code=None,
            raw_label="Cash and cash equivalents",
            raw_value_text="500",
            value=Decimal("500"),
            unit="VND",
            value_status="PRESENT",
            source_page=7,
            extraction_confidence=None,
            review_status="PENDING_REVIEW",
        )
        other_item = StatementItem(
            report_id=other_report.id,
            statement_type="BALANCE_SHEET",
            period_end=date(2024, 12, 31),
            item_code="100",
            normalized_code=None,
            raw_label="Other company's assets",
            raw_value_text="2.000",
            value=Decimal("2000"),
            unit="VND",
            value_status="PRESENT",
            source_page=7,
            extraction_confidence=None,
            review_status="PENDING_REVIEW",
        )

        db.add_all([job, item, second_item, other_item])
        db.commit()

        ids = {
            "company_id": company.id,
            "report_id": report.id,
            "item_id": item.id,
            "second_item_id": second_item.id,
            "other_company_id": other_company.id,
            "other_report_id": other_report.id,
            "other_item_id": other_item.id,
        }

    def override_get_db():
        with TestSession() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: owner

    try:
        with TestClient(app) as client:
            yield client, ids, TestSession
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def item_url(ids, item_id=None):
    item_id = item_id or ids["item_id"]
    return (
        f"/api/v1/my/companies/{ids['company_id']}"
        f"/reports/{ids['report_id']}/statement-items/{item_id}"
    )


def test_correction_updates_item_and_keeps_it_pending(review_api):
    client, ids, _ = review_api

    response = client.patch(
        item_url(ids),
        json={
            "raw_label": "Corrected current assets",
            "raw_value_text": "1.250",
            "value": "1250",
            "value_status": "PRESENT",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["raw_label"] == "Corrected current assets"
    assert Decimal(body["value"]) == Decimal("1250")
    assert body["review_status"] == "PENDING_REVIEW"


def test_value_correction_requires_value_status_together(review_api):
    client, ids, _ = review_api

    response = client.patch(
        item_url(ids),
        json={"value": "1250"},
    )

    assert response.status_code == 422


def test_approved_item_cannot_be_changed_again(review_api):
    client, ids, _ = review_api

    review_response = client.post(
        f"{item_url(ids)}/review",
        json={"review_status": "APPROVED"},
    )
    assert review_response.status_code == 200
    assert review_response.json()["review_status"] == "APPROVED"

    correction_response = client.patch(
        item_url(ids),
        json={"raw_label": "Trying to change approved item"},
    )
    assert correction_response.status_code == 409


def test_cannot_review_another_users_item(review_api):
    client, ids, _ = review_api

    other_item_url = (
        f"/api/v1/my/companies/{ids['other_company_id']}"
        f"/reports/{ids['other_report_id']}/statement-items/"
        f"{ids['other_item_id']}/review"
    )

    response = client.post(
        other_item_url,
        json={"review_status": "APPROVED"},
    )

    assert response.status_code == 404


def test_job_completes_after_last_item_is_reviewed(review_api):
    client, ids, TestSession = review_api

    first_response = client.post(
        f"{item_url(ids)}/review",
        json={"review_status": "APPROVED"},
    )
    assert first_response.status_code == 200

    with TestSession() as db:
        job = db.scalar(
            select(ExtractionJob).where(
                ExtractionJob.report_id == ids["report_id"]
            )
        )
        assert job.status == "REVIEW_REQUIRED"

    second_item_url = item_url(ids, ids["second_item_id"])
    second_response = client.post(
        f"{second_item_url}/review",
        json={"review_status": "REJECTED"},
    )
    assert second_response.status_code == 200

    with TestSession() as db:
        job = db.scalar(
            select(ExtractionJob).where(
                ExtractionJob.report_id == ids["report_id"]
            )
        )
        assert job.status == "COMPLETED"
        assert job.finished_at is not None