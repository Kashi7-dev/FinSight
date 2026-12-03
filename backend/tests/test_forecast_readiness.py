from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from google.genai.errors import ClientError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.api.v1 import analytics, chat
from app.db.base import Base
from app.models.company_profile import CompanyProfile
from app.models.document_chunk import DocumentChunk
from app.models.financial_report import FinancialReport
from app.models.forecast_run import ForecastRun
from app.models.metric_result import MetricResult
from app.models.statement_item import StatementItem
from app.models.user import User
from app.services.forecast_service import approved_observations
from app.services.gemini_quota import quota_guidance
from app.services.metric_run_service import calculate_and_save_report_metrics


@pytest.fixture
def workspace():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        owner = User()
        company = CompanyProfile(name="Three-year test", scope="PRIVATE", owner=owner)
        db.add(company)
        db.flush()
        reports = {}
        for year in (2023, 2024, 2025):
            report = FinancialReport(
                company_profile_id=company.id, uploaded_by_user_id=owner.id,
                origin="USER_UPLOAD", report_type="ANNUAL", statement_scope="CONSOLIDATED",
                fiscal_year=year, period_end=date(year, 12, 31), currency="VND", status="COMPLETED",
                original_filename=f"annual-{year}.pdf",
            )
            db.add(report)
            db.flush()
            reports[year] = report
        yield db, owner, company, reports
    engine.dispose()


def record(db, report, year, amount, *, code="NET_REVENUE", raw="Doanh thu thuần",
           printed="10", table="INCOME_STATEMENT", status="APPROVED", unit="VND", page=11):
    row = StatementItem(
        report_id=report.id, statement_type=table, period_end=date(year, 12, 31),
        raw_label=raw, item_code=printed, normalized_code=code, value=Decimal(amount), unit=unit,
        review_status=status, value_status="PRESENT", source_page=page,
    )
    db.add(row)
    db.flush()
    return row


def test_newly_approved_revenue_unlocks_forecast_without_metric_runs(workspace):
    db, owner, company, reports = workspace
    record(db, reports[2023], 2023, 100)
    pending = record(db, reports[2024], 2024, 120, status="PENDING_REVIEW")
    record(db, reports[2025], 2025, 150)

    first = analytics.create_forecast("ANNUAL", "NET_REVENUE", 2, company, owner, db)
    assert first.run is None
    assert db.scalar(select(ForecastRun)) is None
    assert [point.value for point in analytics.historical_statements("NET_REVENUE", "ANNUAL", company, db)] == [100, None, 150]

    pending.review_status = "APPROVED"
    db.flush()
    next_run = analytics.create_forecast("ANNUAL", "NET_REVENUE", 2, company, owner, db)
    assert [point.forecast_period_end.year for point in next_run.points] == [2026, 2027]
    assert [point.predicted_value for point in next_run.points] == [175, 200]


def test_legacy_profit_requires_printed_total_and_exact_label(workspace):
    db, _, company, reports = workspace
    raw = "Lợi nhuận sau thuế TNDN (mang sang trang sau) (60 = 50 - 51 - 52)"
    record(db, reports[2024], 2024, 42, code=None, raw=raw, printed="60")
    record(db, reports[2025], 2025, 50, code=None, raw=raw, printed="61")
    record(db, reports[2023], 2023, 33, code=None, raw="Lợi nhuận sau thuế của công ty mẹ", printed="60")
    result = approved_observations(db, company.id, "ANNUAL", "CONSOLIDATED_NET_INCOME")
    assert list(result) == [2024]
    assert result[2024].value == 42
    assert result[2024].source_report_id == reports[2024].id
    record(db, reports[2024], 2024, 100)
    run = calculate_and_save_report_metrics(db, reports[2024])
    margin = db.scalar(select(MetricResult).where(
        MetricResult.metric_run_id == run.id, MetricResult.metric_code == "NET_PROFIT_MARGIN",
    ))
    assert margin.result_status == "CALCULATED"
    assert margin.value == 42


def test_comparative_cash_flow_keeps_provenance_and_prefers_primary(workspace):
    db, owner, company, reports = workspace
    fields = {"code":"OPERATING_CASH_FLOW", "printed":"20", "table":"CASH_FLOW", "page":13}
    record(db, reports[2024], 2023, 80, **fields)
    record(db, reports[2024], 2024, 110, **fields)
    record(db, reports[2025], 2025, 200, **fields)
    run = analytics.create_forecast("ANNUAL", "OPERATING_CASH_FLOW", 1, company, owner, db)
    assert run.run is not None
    first = run.history[0]
    assert first.is_comparative and first.source_report_year == 2024 and first.source_page == 13
    assert analytics.forecast_details(run.run.id, company, db)["history"][0].is_comparative
    record(db, reports[2023], 2023, 81, **fields)
    assert approved_observations(db, company.id, "ANNUAL", "OPERATING_CASH_FLOW")[2023].value == 81
    record(db, reports[2023], 2023, 82, **fields)
    assert 2023 not in approved_observations(db, company.id, "ANNUAL", "OPERATING_CASH_FLOW")


def test_comparison_does_not_fill_missing_report_and_units_are_checked(workspace):
    db, owner, company, reports = workspace
    record(db, reports[2023], 2022, 87)
    record(db, reports[2023], 2023, 100)
    record(db, reports[2024], 2024, 120, unit="triệu VND")
    record(db, reports[2025], 2025, 150)
    result = analytics.create_forecast("ANNUAL", "NET_REVENUE", 1, company, owner, db)
    assert result.run is None
    assert [point.period_end.year for point in result.history] == [2023, 2024, 2025]


def test_revenue_trend_returns_citations_without_gemini(workspace, monkeypatch):
    db, owner, company, reports = workspace
    for year, value in [(2023, 100), (2024, 120), (2025, 150)]:
        record(db, reports[year], year, value, page=10)
        db.add(DocumentChunk(report_id=reports[year].id, chunk_index=0, page_start=10, page_end=10,
                             content=f"Doanh thu thuần {year}: {value} VND"))
    db.flush()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    def forbidden(**kwargs):
        pytest.fail("This question should use local figures")
    monkeypatch.setattr(chat.genai, "Client", forbidden)
    reply = chat.ask_question(chat.Question(text="Doanh thu thay đổi như thế nào qua các năm?"), company, owner, db)
    assert "+20,0%" in reply["answer"] and "+25,0%" in reply["answer"]
    assert [row["page"] for row in reply["citations"]] == [10, 10, 10]
    assert [row["report_id"] for row in reply["citations"]] == [reports[year].id for year in (2023, 2024, 2025)]


def test_quota_guidance_classifies_daily_and_per_minute_limits():
    daily = {"error": {"details": [
        {"@type":"type.googleapis.com/google.rpc.QuotaFailure",
         "violations":[{"quotaId":"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
        {"@type":"type.googleapis.com/google.rpc.RetryInfo","retryDelay":"18797.6s"},
    ]}}
    message, delay = quota_guidance(daily)
    assert "hạn mức ngày" in message and delay == 18798
    assert "2 phút" in quota_guidance({}, {"Retry-After":"61"})[0]
    assert quota_guidance({"error":{"details":[{"violations":123}]}})[1] is None


def test_chat_returns_provider_daily_limit_and_retry_after(workspace, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    db, owner, company, reports = workspace
    db.add(DocumentChunk(report_id=reports[2025].id, chunk_index=0, page_start=10, page_end=10,
                         content="Revenue and explanation for the annual statement."))
    db.flush()
    monkeypatch.setenv("GEMINI_API_KEY", "test-only")

    def generate(**kwargs):
        raise ClientError(429, {"error": {
            "status":"RESOURCE_EXHAUSTED", "message":"daily quota limit",
            "details":[{"@type":"google.rpc.RetryInfo", "retryDelay":"18798s"}],
        }})

    monkeypatch.setattr(chat.genai, "Client", lambda **kwargs: nullcontext(
        SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    ))
    with pytest.raises(HTTPException) as failure:
        chat.ask_question(chat.Question(text="Revenue explanation"), company, owner, db)
    assert failure.value.status_code == 429
    assert failure.value.headers == {"Retry-After": "18798"}
    assert "hạn mức ngày" in failure.value.detail
    assert "RESOURCE_EXHAUSTED" not in failure.value.detail
