from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.api.v1.analytics import create_forecast, forecast_details, list_forecasts
from app.db.base import Base
from app.models.background_task import BackgroundTask
from app.models.company_profile import CompanyProfile
from app.models.financial_report import FinancialReport
from app.models.forecast_run import ForecastRun
from app.models.statement_item import StatementItem
from app.models.user import User
from app.services.tabular_import import parse_table, statement_fields


def test_csv_preserves_zero_negative_values_and_missing():
    rows = parse_table(
        b"statement_type,period_end,raw_label,unit,value,value_status\n"
        b"INCOME_STATEMENT,2024-12-31,Net revenue,VND,0,PRESENT\n"
        b"CASH_FLOW,2024-12-31,Capital expenditure,VND,(123.5),PRESENT\n"
        b"CASH_FLOW,2024-12-31,Operating cash flow,VND,,NOT_DISCLOSED\n",
        ".csv",
    )
    items = [statement_fields(item) for _, item in rows]
    assert [item["value"] for item in items] == [Decimal("0"), Decimal("-123.5"), None]
    assert items[0]["normalized_code"] == "NET_REVENUE"
    assert items[1]["raw_value_text"] == "(123.5)"
    assert items[2]["value_status"] == "NOT_DISCLOSED"
    assert all(item["review_status"] == "PENDING_REVIEW" for item in items)


def test_forecast_uses_approved_consecutive_periods_and_compares_actuals():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        user = User()
        db.add(user)
        db.flush()
        company = CompanyProfile(name="Forecast Test", scope="PRIVATE", owner_user_id=user.id)
        db.add(company)
        db.flush()
        for year, amount in [(2022, 100), (2023, 120), (2024, 150), (2025, 170)]:
            end = date(year, 12, 31)
            report = FinancialReport(
                company_profile_id=company.id, uploaded_by_user_id=user.id,
                origin="USER_UPLOAD", report_type="ANNUAL", statement_scope="CONSOLIDATED",
                fiscal_year=year, period_end=end, currency="VND",
            )
            db.add(report)
            db.flush()
            db.add(StatementItem(
                report_id=report.id, statement_type="INCOME_STATEMENT",
                period_end=end, raw_label="Net revenue", normalized_code="NET_REVENUE",
                value=Decimal(amount), value_status="PRESENT", unit="VND",
                review_status="APPROVED" if year in (2022, 2024) else "PENDING_REVIEW",
            ))
        db.commit()
        response = create_forecast(company=company, user=user, db=db)
        assert response.run is None
        assert db.scalar(select(ForecastRun)) is None

        item_2023 = db.scalar(select(StatementItem).where(StatementItem.period_end == date(2023, 12, 31)))
        item_2023.review_status = "APPROVED"
        db.commit()
        response = create_forecast(company=company, user=user, horizon_periods=3, db=db)
        assert response.holdout_absolute_error == Decimal("10")
        assert response.points[0].forecast_period_end == date(2025, 12, 31)
        assert response.points[0].predicted_value == Decimal("175")
        assert response.run.horizon_periods == 3
        assert [point.forecast_period_end for point in response.points] == [
            date(2025, 12, 31), date(2026, 12, 31), date(2027, 12, 31),
        ]
        assert [point.predicted_value for point in response.points] == [
            Decimal("175"), Decimal("200"), Decimal("225"),
        ]
        assert [run.id for run in list_forecasts("ANNUAL", "NET_REVENUE", company, db)] == [
            response.run.id
        ]
        assert list_forecasts("QUARTERLY", None, company, db) == []
        other_company = CompanyProfile(name="Other", scope="PRIVATE", owner_user_id=user.id)
        db.add(other_company)
        db.flush()
        assert list_forecasts(None, None, other_company, db) == []

        item_2025 = db.scalar(select(StatementItem).where(StatementItem.period_end == date(2025, 12, 31)))
        item_2025.review_status = "APPROVED"
        db.commit()
        details = forecast_details(response.run.id, company, db)
        assert details["actuals"][0]["absolute_error"] == Decimal("5")
        assert len(details["points"]) == 3


def test_invalid_csv_reports_row_number():
    with pytest.raises(ValueError, match="row 2"):
        parse_table(
            b"statement_type,period_end,raw_label,unit,value\n"
            b"INCOME_STATEMENT,2024-12-31,Net revenue,VND,NaN\n",
            ".csv",
        )


def test_csv_upload_enters_review_and_rejects_duplicate_file(monkeypatch, tmp_path):
    from io import BytesIO

    from fastapi import HTTPException, UploadFile
    from starlette.datastructures import Headers

    from app.api.v1.private_companies import upload_private_report
    from app.models.extraction_job import ExtractionJob
    from app.services import file_storage

    monkeypatch.setattr(file_storage, "STORAGE_DIR", tmp_path)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    content = (
        b"statement_type,period_end,raw_label,unit,value\n"
        b"INCOME_STATEMENT,2024-12-31,Net revenue,VND,500\n"
    )

    class InMemoryUpload(BytesIO):
        _rolled = False

    with Session(engine, expire_on_commit=False) as db:
        user = User()
        db.add(user)
        db.flush()
        company = CompanyProfile(name="Import Test", scope="PRIVATE", owner_user_id=user.id)
        db.add(company)
        db.commit()

        def upload():
            report_file = UploadFile(
                file=InMemoryUpload(content), filename="example.csv",
                headers=Headers({"content-type": "text/csv"}),
            )
            operation = upload_private_report(
                company_id=company.id, file=report_file,
                report_type="ANNUAL", statement_scope="CONSOLIDATED",
                fiscal_year=2024, currency="VND", fiscal_quarter=None,
                period_start=None, period_end=date(2024, 12, 31),
                presentation_unit=None, audit_status=None, current_user=user, db=db,
            )
            # In-memory uploads complete without an external worker process.
            try:
                operation.send(None)
            finally:
                operation.close()
            raise AssertionError("In-memory upload unexpectedly suspended")

        with pytest.raises(StopIteration) as finished:
            upload()
        accepted = finished.value.value
        assert accepted.job_status == "REVIEW_REQUIRED"
        assert db.get(ExtractionJob, accepted.extraction_job_id).status == "REVIEW_REQUIRED"
        assert db.scalar(select(StatementItem)).value == Decimal(500)
        assert db.scalar(select(BackgroundTask.id)) is None
        with pytest.raises(HTTPException) as duplicate:
            upload()
        assert duplicate.value.status_code == 409
        assert len(list(tmp_path.iterdir())) == 1


def test_questions_keep_verified_report_citations(monkeypatch):
    from types import SimpleNamespace

    from app.api.v1 import chat
    from app.models.document_chunk import DocumentChunk

    class FakeClient:
        def __init__(self, **kwargs):
            self.models = self

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def generate_content(self, **kwargs):
            assert "125" in kwargs["contents"]
            return SimpleNamespace(text='{"answer":"Revenue was 125 VND [1].","citations":[1]}')

    monkeypatch.setenv("GEMINI_API_KEY", "test-value")
    monkeypatch.setattr(chat.genai, "Client", FakeClient)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        owner = User()
        db.add(owner)
        db.flush()
        company = CompanyProfile(name="Q&A Test", scope="PRIVATE", owner_user_id=owner.id)
        db.add(company)
        db.flush()
        report = FinancialReport(
            company_profile_id=company.id, uploaded_by_user_id=owner.id,
            origin="USER_UPLOAD", report_type="ANNUAL", statement_scope="CONSOLIDATED",
            fiscal_year=2024, period_end=date(2024, 12, 31), currency="VND",
            original_filename="annual.pdf",
        )
        db.add(report)
        db.flush()
        db.add(DocumentChunk(
            report_id=report.id, chunk_index=0, page_start=7, page_end=7,
            content="The net revenue for 2024 was 125 VND.",
        ))
        db.commit()

        reply = chat.ask_question(chat.Question(text="What was net revenue?", report_id=report.id),
                                  company=company, user=owner, db=db)
        assert reply["citations"][0]["page"] == 7
        entries = chat.chat_history(reply["session_id"], company=company, user=owner, db=db)
        answer = next(entry for entry in entries if entry.role == "ASSISTANT")
        assert answer.citations == reply["citations"]
        assert answer.citations[0]["source"].endswith("/file")
