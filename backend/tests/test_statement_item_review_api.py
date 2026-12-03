from datetime import date
from decimal import Decimal

import app.models  # Đăng ký các model trong Base.metadata.
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.models.metric_run import MetricRun
from app.api.dependencies import get_current_user
from app.db.base import Base
from app.db.dependencies import get_db
from app.main import app
from app.models.company_profile import CompanyProfile
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.statement_item import StatementItem
from app.models.user import User
from app.models.metric_input import MetricInput
from app.models.metric_result import MetricResult
from app.services.metric_run_service import (
    calculate_and_save_report_metrics,
)
from sqlalchemy import create_engine, select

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


def test_delete_all_pending_statement_items_marks_report_retryable(review_api):
    client, ids, TestSession = review_api

    response = client.delete(
        f"/api/v1/my/companies/{ids['company_id']}"
        f"/reports/{ids['report_id']}/statement-items"
    )

    assert response.status_code == 200
    assert response.json() == {"deleted_count": 2}
    assert client.get(
        f"/api/v1/my/companies/{ids['company_id']}"
        f"/reports/{ids['report_id']}/statement-items"
    ).json() == []

    with TestSession() as db:
        report = db.get(FinancialReport, ids["report_id"])
        job = db.scalar(
            select(ExtractionJob).where(ExtractionJob.report_id == ids["report_id"])
        )
        assert report.status == "FAILED"
        assert job.status == "FAILED"
        assert "cleared" in job.error_message

    retry = client.post(
        f"/api/v1/my/companies/{ids['company_id']}"
        f"/reports/{ids['report_id']}/retry"
    )
    assert retry.status_code == 202
    assert retry.json()["job_status"] == "QUEUED"

    with TestSession() as db:
        report = db.get(FinancialReport, ids["report_id"])
        jobs = list(db.scalars(
            select(ExtractionJob)
            .where(ExtractionJob.report_id == ids["report_id"])
            .order_by(ExtractionJob.attempt_number)
        ).all())
        assert report.status == "UPLOADED"
        assert [job.status for job in jobs] == ["FAILED", "QUEUED"]


def test_delete_all_statement_items_rejects_mixed_review_status(review_api):
    client, ids, TestSession = review_api
    with TestSession() as db:
        item = db.get(StatementItem, ids["item_id"])
        item.review_status = "APPROVED"
        db.commit()

    response = client.delete(
        f"/api/v1/my/companies/{ids['company_id']}"
        f"/reports/{ids['report_id']}/statement-items"
    )

    assert response.status_code == 409
    assert response.json()["detail"].startswith("Clear is allowed only")


def test_empty_review_required_report_can_be_retried(review_api):
    client, ids, TestSession = review_api
    with TestSession() as db:
        for item_id in (ids["item_id"], ids["second_item_id"]):
            db.delete(db.get(StatementItem, item_id))
        report = db.get(FinancialReport, ids["report_id"])
        report.status = "REVIEW_REQUIRED"
        db.commit()

    response = client.post(
        f"/api/v1/my/companies/{ids['company_id']}"
        f"/reports/{ids['report_id']}/retry"
    )

    assert response.status_code == 202
    assert response.json()["job_status"] == "QUEUED"
        
def test_correction_sets_normalized_code_and_keeps_item_pending(review_api):
    client, ids, _ = review_api

    response = client.patch(
        item_url(ids),
        json={"normalized_code": "CURRENT_ASSETS"},
    )

    assert response.status_code == 200

    body = response.json()
    assert body["normalized_code"] == "CURRENT_ASSETS"
    assert body["raw_label"] == "Current assets"
    assert Decimal(body["value"]) == Decimal("1000")
    assert body["review_status"] == "PENDING_REVIEW"
def test_metric_run_service_saves_results_and_inputs(review_api):
    _, ids, TestSession = review_api

    current_period = date(2024, 12, 31)
    opening_period = date(2023, 12, 31)

    with TestSession() as db:
        report = db.get(FinancialReport, ids["report_id"])

        current_assets = db.get(StatementItem, ids["item_id"])
        current_assets.normalized_code = "CURRENT_ASSETS"
        current_assets.value = Decimal("120")
        current_assets.raw_value_text = "120"
        current_assets.review_status = "APPROVED"

        cash = db.get(StatementItem, ids["second_item_id"])
        cash.normalized_code = "CASH_EQUIVALENTS"
        cash.value = Decimal("15")
        cash.raw_value_text = "15"
        cash.review_status = "APPROVED"

        rows = [
            ("CURRENT_LIABILITIES", "60", current_period, "BALANCE_SHEET"),
            ("SHORT_TERM_INVESTMENTS", "5", current_period, "BALANCE_SHEET"),
            ("SHORT_TERM_RECEIVABLES", "10", current_period, "BALANCE_SHEET"),
            ("GROSS_PROFIT", "40", current_period, "INCOME_STATEMENT"),
            ("NET_REVENUE", "100", current_period, "INCOME_STATEMENT"),
            (
                "CONSOLIDATED_NET_INCOME",
                "20",
                current_period,
                "INCOME_STATEMENT",
            ),
            ("TOTAL_LIABILITIES", "100", current_period, "BALANCE_SHEET"),
            ("TOTAL_ASSETS", "200", current_period, "BALANCE_SHEET"),
            ("TOTAL_EQUITY", "100", current_period, "BALANCE_SHEET"),
            ("TOTAL_ASSETS", "150", opening_period, "BALANCE_SHEET"),
            ("TOTAL_EQUITY", "80", opening_period, "BALANCE_SHEET"),
        ]

        db.add_all(
            [
                StatementItem(
                    report_id=report.id,
                    statement_type=statement_type,
                    period_end=period_end,
                    item_code=None,
                    normalized_code=code,
                    raw_label=code,
                    raw_value_text=value,
                    value=Decimal(value),
                    unit="VND",
                    value_status="PRESENT",
                    source_page=7,
                    extraction_confidence=None,
                    review_status="APPROVED",
                )
                for code, value, period_end, statement_type in rows
            ]
        )
        db.commit()

        run = calculate_and_save_report_metrics(db, report)

        results = db.scalars(
            select(MetricResult).where(
                MetricResult.metric_run_id == run.id
            )
        ).all()

        inputs = db.scalars(
            select(MetricInput)
            .join(
                MetricResult,
                MetricResult.id == MetricInput.metric_result_id,
            )
            .where(MetricResult.metric_run_id == run.id)
        ).all()

        result_by_code = {
            result.metric_code: result
            for result in results
        }

        assert run.status == "COMPLETED"
        assert len(results) == 15
        assert len(inputs) == 26

        assert result_by_code["CURRENT_RATIO"].value == Decimal("2")
        assert result_by_code["QUICK_RATIO"].value == Decimal("0.5")
        assert result_by_code["GROSS_PROFIT_MARGIN"].value == Decimal("40")
        assert result_by_code["NET_PROFIT_MARGIN"].value == Decimal("20")
        assert result_by_code["LIABILITIES_TO_ASSETS"].value == Decimal("50")
        assert result_by_code["LIABILITIES_TO_EQUITY"].value == Decimal("1")
        assert abs(
            result_by_code["ROA"].value
            - (Decimal("20") / Decimal("175") * Decimal("100"))
        ) < Decimal("0.000001")
        assert abs(
            result_by_code["ROE"].value
            - (Decimal("20") / Decimal("90") * Decimal("100"))
        ) < Decimal("0.000001")
        
def test_calculate_metrics_endpoint_returns_fifteen_results(review_api):
    client, ids, _ = review_api

    response = client.post(
        f"/api/v1/my/companies/{ids['company_id']}"
        f"/reports/{ids['report_id']}/metrics"
    )

    assert response.status_code == 201

    body = response.json()
    assert len(body) == 15

    metric_codes = {item["metric_code"] for item in body}
    assert metric_codes == {
        "REVENUE_GROWTH",
        "NET_INCOME_GROWTH",
        "OPERATING_MARGIN",
        "INTEREST_COVERAGE",
        "ASSET_TURNOVER",
        "OPERATING_CASH_FLOW",
        "FREE_CASH_FLOW",
        "CURRENT_RATIO",
        "QUICK_RATIO",
        "GROSS_PROFIT_MARGIN",
        "NET_PROFIT_MARGIN",
        "LIABILITIES_TO_ASSETS",
        "LIABILITIES_TO_EQUITY",
        "ROA",
        "ROE",
    }

    # Fixture này chưa có khoản mục nào được APPROVED,
    # nên endpoint phải báo thiếu dữ liệu thay vì đoán kết quả.
    assert all(
        item["result_status"] == "INSUFFICIENT_DATA"
        for item in body
    )
    assert all(item["value"] is None for item in body)


def test_cannot_calculate_metrics_for_another_users_report(review_api):
    client, ids, _ = review_api

    response = client.post(
        f"/api/v1/my/companies/{ids['other_company_id']}"
        f"/reports/{ids['other_report_id']}/metrics"
    )

    assert response.status_code == 404
def test_get_metric_run_results_returns_saved_results(review_api):
    client, ids, _ = review_api

    post_response = client.post(
        f"/api/v1/my/companies/{ids['company_id']}"
        f"/reports/{ids['report_id']}/metrics"
    )
    assert post_response.status_code == 201

    run_id = post_response.json()[0]["metric_run_id"]

    get_response = client.get(
        f"/api/v1/my/companies/{ids['company_id']}"
        f"/metric-runs/{run_id}/results"
    )

    assert get_response.status_code == 200

    results = get_response.json()
    assert len(results) == 15
    assert {item["metric_run_id"] for item in results} == {run_id}
    assert all(
        item["result_status"] == "INSUFFICIENT_DATA"
        for item in results
    )


def test_cannot_get_another_users_metric_run_results(review_api):
    client, ids, TestSession = review_api

    with TestSession() as db:
        other_run = MetricRun(
            company_profile_id=ids["other_company_id"],
            formula_set_version="test-v1",
            status="COMPLETED",
        )
        db.add(other_run)
        db.commit()
        other_run_id = other_run.id

    response = client.get(
        f"/api/v1/my/companies/{ids['other_company_id']}"
        f"/metric-runs/{other_run_id}/results"
    )

    assert response.status_code == 404
def test_get_metric_result_inputs_returns_source_item(review_api):
    client, ids, TestSession = review_api

    with TestSession() as db:
        run = MetricRun(
            company_profile_id=ids["company_id"],
            period_end=date(2024, 12, 31),
            formula_set_version="test-v1",
            status="COMPLETED",
        )
        db.add(run)
        db.flush()

        result = MetricResult(
            metric_run_id=run.id,
            metric_code="CURRENT_RATIO",
            period_end=date(2024, 12, 31),
            value=Decimal("2"),
            unit="x",
            result_status="CALCULATED",
            formula_version="test-v1",
            explanation="Test calculation",
        )
        db.add(result)
        db.flush()

        item = db.get(StatementItem, ids["item_id"])
        db.add(
            MetricInput(
                metric_result_id=result.id,
                statement_item_id=item.id,
                input_role="current_assets",
                display_order=1,
            )
        )
        db.commit()

        run_id = run.id
        result_id = result.id

    response = client.get(
        f"/api/v1/my/companies/{ids['company_id']}"
        f"/metric-runs/{run_id}/results/{result_id}/inputs"
    )

    assert response.status_code == 200
    body = response.json()

    assert len(body) == 1
    assert body[0]["input_role"] == "current_assets"
    assert body[0]["statement_item_id"] == str(ids["item_id"])
    assert body[0]["raw_label"] == "Current assets"
    assert body[0]["value"] == "1000.000000"
    assert body[0]["period_end"] == "2024-12-31"
    assert body[0]["source_page"] == 7


def test_cannot_get_another_users_metric_result_inputs(review_api):
    client, ids, TestSession = review_api

    with TestSession() as db:
        run = MetricRun(
            company_profile_id=ids["other_company_id"],
            period_end=date(2024, 12, 31),
            formula_set_version="test-v1",
            status="COMPLETED",
        )
        db.add(run)
        db.flush()

        result = MetricResult(
            metric_run_id=run.id,
            metric_code="CURRENT_RATIO",
            period_end=date(2024, 12, 31),
            value=None,
            unit="x",
            result_status="INSUFFICIENT_DATA",
            formula_version="test-v1",
            explanation="Test result",
        )
        db.add(result)
        db.flush()

        item = db.get(StatementItem, ids["other_item_id"])
        db.add(
            MetricInput(
                metric_result_id=result.id,
                statement_item_id=item.id,
                input_role="current_assets",
                display_order=1,
            )
        )
        db.commit()

        run_id = run.id
        result_id = result.id

    response = client.get(
        f"/api/v1/my/companies/{ids['other_company_id']}"
        f"/metric-runs/{run_id}/results/{result_id}/inputs"
    )

    assert response.status_code == 404
