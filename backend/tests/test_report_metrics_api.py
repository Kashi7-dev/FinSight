from datetime import date
from decimal import Decimal
from uuid import UUID

import app.models
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import get_current_user, require_admin
from app.db.base import Base
from app.db.dependencies import get_db
from app.core.security import create_access_token
from app.main import app
from app.models.company_profile import CompanyProfile
from app.models.data_source import DataSource
from app.models.financial_report import FinancialReport
from app.models.metric_input import MetricInput
from app.models.metric_result import MetricResult
from app.models.metric_run import MetricRun
from app.models.forecast_run import ForecastRun
from app.models.statement_item import StatementItem
from app.models.user import User


@pytest.fixture
def metrics_api():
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
        admin = User(role="ADMIN")
        db.add(admin)
        db.flush()

        private_company = CompanyProfile(
            name="Private Metrics Test",
            scope="PRIVATE",
            owner_user_id=admin.id,
        )
        shared_company = CompanyProfile(
            name="Shared Metrics Test",
            ticker_symbol="SMT",
            scope="SHARED",
            owner_user_id=None,
        )
        source = DataSource(
            source_code="HNX",
            name="Hanoi Stock Exchange",
            source_type="SCRAPER",
            base_url="https://www.hnx.vn",
            is_active=True,
        )
        db.add_all([private_company, shared_company, source])
        db.flush()

        private_report = FinancialReport(
            company_profile_id=private_company.id,
            uploaded_by_user_id=admin.id,
            data_source_id=None,
            origin="USER_UPLOAD",
            report_type="ANNUAL",
            statement_scope="CONSOLIDATED",
            fiscal_year=2024,
            period_start=date(2024, 1, 1),
            period_end=date(2024, 12, 31),
            currency="VND",
            original_filename="private-2024.pdf",
            storage_key="private_reports/private-2024.pdf",
            status="COMPLETED",
        )
        shared_report = FinancialReport(
            company_profile_id=shared_company.id,
            uploaded_by_user_id=None,
            data_source_id=source.id,
            origin="EXTERNAL",
            report_type="ANNUAL",
            statement_scope="CONSOLIDATED",
            fiscal_year=2024,
            period_start=date(2024, 1, 1),
            period_end=date(2024, 12, 31),
            currency="VND",
            original_filename="shared-2024.pdf",
            storage_key="storage/shared_reports/shared-2024.pdf",
            source_url="https://example.test/shared-2024.pdf",
            status="COMPLETED",
        )
        db.add_all([private_report, shared_report])
        db.flush()

        current_items = {
            "CURRENT_ASSETS": ("BALANCE_SHEET", "200"),
            "CURRENT_LIABILITIES": ("BALANCE_SHEET", "100"),
            "CASH_EQUIVALENTS": ("BALANCE_SHEET", "50"),
            "SHORT_TERM_INVESTMENTS": ("BALANCE_SHEET", "10"),
            "SHORT_TERM_RECEIVABLES": ("BALANCE_SHEET", "20"),
            "GROSS_PROFIT": ("INCOME_STATEMENT", "40"),
            "NET_REVENUE": ("INCOME_STATEMENT", "100"),
            "CONSOLIDATED_NET_INCOME": ("INCOME_STATEMENT", "20"),
            "TOTAL_LIABILITIES": ("BALANCE_SHEET", "100"),
            "TOTAL_ASSETS": ("BALANCE_SHEET", "200"),
            "TOTAL_EQUITY": ("BALANCE_SHEET", "100"),
            "OPERATING_INCOME": ("INCOME_STATEMENT", "30"),
            "PROFIT_BEFORE_TAX": ("INCOME_STATEMENT", "25"),
            "INTEREST_EXPENSE": ("INCOME_STATEMENT", "5"),
            "OPERATING_CASH_FLOW": ("CASH_FLOW", "30"),
            "CAPITAL_EXPENDITURE": ("CASH_FLOW", "-10"),
        }
        opening_items = {
            "TOTAL_ASSETS": ("BALANCE_SHEET", "150"),
            "TOTAL_EQUITY": ("BALANCE_SHEET", "80"),
            "NET_REVENUE": ("INCOME_STATEMENT", "80"),
            "CONSOLIDATED_NET_INCOME": ("INCOME_STATEMENT", "15"),
        }

        for report in (private_report, shared_report):
            items = []
            for period_end, period_items in (
                (date(2024, 12, 31), current_items),
                (date(2023, 12, 31), opening_items),
            ):
                for code, (statement_type, raw_value) in period_items.items():
                    items.append(
                        StatementItem(
                            report_id=report.id,
                            statement_type=statement_type,
                            period_end=period_end,
                            item_code=code,
                            normalized_code=code,
                            raw_label=code,
                            raw_value_text=raw_value,
                            value=Decimal(raw_value),
                            value_status="PRESENT",
                            unit="VND",
                            review_status="APPROVED",
                        )
                    )
            db.add_all(items)

        db.commit()
        ids = {
            "user_id": admin.id,
            "private_company_id": private_company.id,
            "private_report_id": private_report.id,
            "shared_report_id": shared_report.id,
        }

    def override_get_db():
        with TestSession() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[require_admin] = lambda: admin
    try:
        with TestClient(app) as client:
            yield client, ids, TestSession
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def assert_report_metrics_saved(TestSession, report_id, run_id):
    run_id = UUID(str(run_id))
    with TestSession() as db:
        run = db.get(MetricRun, run_id)
        assert run is not None
        assert run.report_id == report_id
        assert run.status == "COMPLETED"

        results = db.scalars(
            select(MetricResult).where(MetricResult.metric_run_id == run_id)
        ).all()
        result_by_code = {result.metric_code: result for result in results}
        assert len(results) == 15

        assert result_by_code["CURRENT_RATIO"].value == Decimal("2")
        assert result_by_code["CURRENT_RATIO"].result_status == "CALCULATED"
        assert result_by_code["QUICK_RATIO"].value == Decimal("0.8")
        assert result_by_code["GROSS_PROFIT_MARGIN"].value == Decimal("40")
        assert result_by_code["NET_PROFIT_MARGIN"].value == Decimal("20")
        assert result_by_code["LIABILITIES_TO_ASSETS"].value == Decimal("50")
        assert result_by_code["REVENUE_GROWTH"].value == Decimal("25")

        inputs = db.scalars(
            select(MetricInput)
            .join(MetricResult, MetricResult.id == MetricInput.metric_result_id)
            .where(MetricResult.metric_run_id == run_id)
        ).all()
        assert inputs
        input_items = [
            db.get(StatementItem, item.statement_item_id)
            for item in inputs
        ]
        assert all(
            item is not None
            and item.report_id == report_id
            and item.review_status == "APPROVED"
            for item in input_items
        )


def test_private_uploaded_report_metrics_use_approved_extracted_items(metrics_api):
    client, ids, TestSession = metrics_api

    response = client.post(
        f"/api/v1/my/companies/{ids['private_company_id']}"
        f"/reports/{ids['private_report_id']}/metrics"
    )

    assert response.status_code == 201
    results = response.json()
    assert len(results) == 15
    run_ids = {item["metric_run_id"] for item in results}
    assert len(run_ids) == 1
    assert_report_metrics_saved(
        TestSession,
        ids["private_report_id"],
        next(iter(run_ids)),
    )


def test_metrics_choose_balance_sheet_totals_and_prior_flow_period(metrics_api):
    client, ids, TestSession = metrics_api

    with TestSession() as db:
        report = db.get(FinancialReport, ids["private_report_id"])
        assert report is not None
        db.add_all(
            [
                StatementItem(
                    report_id=report.id, statement_type="BALANCE_SHEET",
                    period_end=date(2024, 12, 31), item_code="140",
                    normalized_code="INVENTORY", raw_label="Hàng tồn kho",
                    value=Decimal("50"), raw_value_text="50", unit="VND",
                    value_status="PRESENT", review_status="APPROVED",
                ),
                StatementItem(
                    report_id=report.id, statement_type="BALANCE_SHEET",
                    period_end=date(2024, 12, 31), item_code="141",
                    normalized_code="INVENTORY", raw_label="Hàng tồn kho",
                    value=Decimal("45"), raw_value_text="45", unit="VND",
                    value_status="PRESENT", review_status="APPROVED",
                ),
                StatementItem(
                    report_id=report.id, statement_type="BALANCE_SHEET",
                    period_end=date(2024, 1, 1), item_code="140",
                    normalized_code="INVENTORY", raw_label="Hàng tồn kho",
                    value=Decimal("40"), raw_value_text="40", unit="VND",
                    value_status="PRESENT", review_status="APPROVED",
                ),
                StatementItem(
                    report_id=report.id, statement_type="BALANCE_SHEET",
                    period_end=date(2024, 1, 1), item_code="141",
                    normalized_code="INVENTORY", raw_label="Hàng tồn kho",
                    value=Decimal("35"), raw_value_text="35", unit="VND",
                    value_status="PRESENT", review_status="APPROVED",
                ),
                StatementItem(
                    report_id=report.id, statement_type="BALANCE_SHEET",
                    period_end=date(2024, 1, 1), item_code="270",
                    normalized_code="TOTAL_ASSETS", raw_label="Tổng tài sản",
                    value=Decimal("180"), raw_value_text="180", unit="VND",
                    value_status="PRESENT", review_status="APPROVED",
                ),
                StatementItem(
                    report_id=report.id, statement_type="BALANCE_SHEET",
                    period_end=date(2024, 1, 1), item_code="400",
                    normalized_code="TOTAL_EQUITY", raw_label="Vốn chủ sở hữu",
                    value=Decimal("90"), raw_value_text="90", unit="VND",
                    value_status="PRESENT", review_status="APPROVED",
                ),
                StatementItem(
                    report_id=report.id, statement_type="BALANCE_SHEET",
                    period_end=date(2024, 1, 1), item_code="410",
                    normalized_code="TOTAL_EQUITY", raw_label="Vốn chủ sở hữu",
                    value=Decimal("90"), raw_value_text="90", unit="VND",
                    value_status="PRESENT", review_status="APPROVED",
                ),
            ]
        )
        db.commit()

    response = client.post(
        f"/api/v1/my/companies/{ids['private_company_id']}"
        f"/reports/{ids['private_report_id']}/metrics"
    )
    assert response.status_code == 201, response.text
    results = {item["metric_code"]: item for item in response.json()}
    assert Decimal(str(results["QUICK_RATIO"]["value"])) == Decimal("1.5")
    assert Decimal(str(results["REVENUE_GROWTH"]["value"])) == Decimal("25")
    assert abs(
        Decimal(str(results["NET_INCOME_GROWTH"]["value"]))
        - Decimal(100) / Decimal(3)
    ) < Decimal("0.000001")

    run_id = UUID(str(results["QUICK_RATIO"]["metric_run_id"]))
    with TestSession() as db:
        quick_ratio = db.scalar(
            select(MetricResult).where(
                MetricResult.metric_run_id == run_id,
                MetricResult.metric_code == "QUICK_RATIO",
            )
        )
        assert quick_ratio is not None
        inputs = db.scalars(
            select(MetricInput).where(MetricInput.metric_result_id == quick_ratio.id)
        ).all()
        input_items = [db.get(StatementItem, row.statement_item_id) for row in inputs]
        inventory_inputs = [item for item in input_items if item.normalized_code == "INVENTORY"]
        assert len(inventory_inputs) == 1
        assert inventory_inputs[0].item_code == "140"
        assert inventory_inputs[0].value == Decimal("50")


def test_shared_report_metrics_use_approved_extracted_items(metrics_api):
    client, ids, TestSession = metrics_api

    response = client.post(
        f"/api/v1/admin/reports/{ids['shared_report_id']}/metrics"
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "COMPLETED"
    assert_report_metrics_saved(
        TestSession,
        ids["shared_report_id"],
        body["run_id"],
    )


def test_forecast_api_returns_multiple_periods_and_details(metrics_api):
    client, ids, TestSession = metrics_api
    with TestSession() as db:
        company = db.get(CompanyProfile, ids["private_company_id"])
        report = FinancialReport(
            company_profile_id=company.id,
            uploaded_by_user_id=ids["user_id"],
            origin="USER_UPLOAD",
            report_type="ANNUAL",
            statement_scope="CONSOLIDATED",
            fiscal_year=2022,
            period_end=date(2022, 12, 31),
            currency="VND",
            status="COMPLETED",
        )
        db.add(report)
        db.flush()
        db.add(StatementItem(
            report_id=report.id,
            statement_type="INCOME_STATEMENT",
            period_end=date(2022, 12, 31),
            item_code="NET_REVENUE",
            normalized_code="NET_REVENUE",
            raw_label="Net revenue",
            value=Decimal("60"),
            value_status="PRESENT",
            unit="VND",
            review_status="APPROVED",
        ))
        prior_report = FinancialReport(
            company_profile_id=company.id,
            uploaded_by_user_id=ids["user_id"],
            origin="USER_UPLOAD",
            report_type="ANNUAL",
            statement_scope="CONSOLIDATED",
            fiscal_year=2023,
            period_end=date(2023, 12, 31),
            currency="VND",
            status="COMPLETED",
        )
        db.add(prior_report)
        db.flush()
        db.add(StatementItem(
            report_id=prior_report.id,
            statement_type="INCOME_STATEMENT",
            period_end=date(2023, 12, 31),
            item_code="NET_REVENUE",
            normalized_code="NET_REVENUE",
            raw_label="Net revenue",
            value=Decimal("80"),
            value_status="PRESENT",
            unit="VND",
            review_status="APPROVED",
        ))
        db.commit()

    token, _ = create_access_token(str(ids["user_id"]))
    headers = {"Authorization": f"Bearer {token}"}
    response = client.post(
        f"/api/v1/analytics/{ids['private_company_id']}/forecasts"
        "?frequency=ANNUAL&code=NET_REVENUE&horizon_periods=2",
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["run"]["horizon_periods"] == 2
    assert [point["predicted_value"] for point in body["points"]] == ["120.000000", "140.000000"]
    assert [point["forecast_period_end"] for point in body["points"]] == [
        "2025-12-31", "2026-12-31",
    ]

    details = client.get(
        f"/api/v1/analytics/{ids['private_company_id']}/forecasts/{body['run']['id']}",
        headers=headers,
    )
    assert details.status_code == 200
    assert len(details.json()["points"]) == 2
    assert details.json()["holdout_absolute_error"] == "0.000000"


def test_forecast_api_rejects_horizon_outside_supported_range(metrics_api):
    client, ids, _ = metrics_api
    token, _ = create_access_token(str(ids["user_id"]))
    response = client.post(
        f"/api/v1/analytics/{ids['private_company_id']}/forecasts?horizon_periods=9",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 422


def test_metric_history_filters_and_exports_csv_and_xlsx(metrics_api):
    client, ids, TestSession = metrics_api
    with TestSession() as db:
        report = db.get(FinancialReport, ids["shared_report_id"])
        run = MetricRun(
            company_profile_id=report.company_profile_id,
            report_id=ids["shared_report_id"],
            period_start=date(2024, 1, 1),
            period_end=date(2024, 12, 31),
            formula_set_version="test-v1",
            status="COMPLETED",
        )
        db.add(run)
        db.flush()
        result = MetricResult(
            metric_run_id=run.id,
            metric_code="NET_REVENUE",
            period_end=date(2024, 12, 31),
            value=Decimal("100"),
            unit="VND",
            result_status="CALCULATED",
            formula_version="test-v1",
        )
        db.add(result)
        db.commit()

    with TestSession() as db:
        company_id = db.get(FinancialReport, ids["shared_report_id"]).company_profile_id
    response = client.get(
        f"/api/v1/analytics/{company_id}/metrics?codes=NET_REVENUE&frequency=ANNUAL"
        "&start=2024-01-01&end=2024-12-31"
    )
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["value"] == "100.000000"

    csv_response = client.get(
        f"/api/v1/analytics/{company_id}/metrics.csv?codes=NET_REVENUE&frequency=ANNUAL"
    )
    assert csv_response.status_code == 200
    assert "NET_REVENUE" in csv_response.text
    assert "100.000000" in csv_response.text

    xlsx_response = client.get(
        f"/api/v1/analytics/{company_id}/metrics.xlsx?codes=NET_REVENUE&frequency=ANNUAL"
    )
    assert xlsx_response.status_code == 200
    assert xlsx_response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    from io import BytesIO
    from openpyxl import load_workbook

    sheet = load_workbook(BytesIO(xlsx_response.content), read_only=True).active
    assert list(sheet.values)[1][1:3] == ("NET_REVENUE", "100.000000")


def test_metric_history_rejects_reversed_date_range(metrics_api):
    client, ids, TestSession = metrics_api
    with TestSession() as db:
        company_id = db.get(FinancialReport, ids["shared_report_id"]).company_profile_id
    response = client.get(
        f"/api/v1/analytics/{company_id}/metrics"
        "?start=2024-12-31&end=2024-01-01"
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "start cannot be after end"


def test_guest_cannot_create_forecast_for_private_company(metrics_api):
    client, ids, _ = metrics_api
    response = client.post(
        f"/api/v1/analytics/{ids['private_company_id']}/forecasts"
        "?frequency=ANNUAL&code=NET_REVENUE&horizon_periods=1"
    )
    assert response.status_code in (401, 404)


def test_private_analytics_are_not_visible_to_another_user(metrics_api):
    client, ids, TestSession = metrics_api
    with TestSession() as db:
        other_user = User(role="USER")
        db.add(other_user)
        db.commit()
        other_user_id = other_user.id
    token, _ = create_access_token(str(other_user_id))
    response = client.get(
        f"/api/v1/analytics/{ids['private_company_id']}/metrics",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404
