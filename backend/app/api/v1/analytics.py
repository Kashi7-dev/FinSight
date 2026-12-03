import csv
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import bearer_scheme, get_current_user
from app.db.dependencies import get_db
from app.models.company_profile import CompanyProfile
from app.models.forecast_point import ForecastPoint
from app.models.forecast_run import ForecastRun
from app.models.data_source import DataSource
from app.models.financial_report import FinancialReport
from app.models.metric_input import MetricInput
from app.models.metric_result import MetricResult
from app.models.statement_item import StatementItem
from app.models.metric_run import MetricRun
from app.models.user import User
from app.schemas.forecast import (
    ForecastDetailsResponse,
    ForecastPointResponse,
    ForecastRunSummary,
    HistoricalPoint,
)
from app.schemas.metric import MetricResultResponse
from app.schemas.statement_item import StatementItemResponse
from app.services.metric_calculation_service import METRIC_FORMULAS, QUICK_RATIO_COMPONENTS_FORMULA
from app.services.forecast_service import approved_observations, forecast_drift, next_period

router = APIRouter(prefix="/analytics", tags=["Analytics"])
Frequency = Literal["ANNUAL", "QUARTERLY"]
Target = Literal["NET_REVENUE", "CONSOLIDATED_NET_INCOME", "OPERATING_CASH_FLOW"]


def accessible_company(
    company_id: UUID,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> CompanyProfile:
    company = db.get(CompanyProfile, company_id)
    if company is not None:
        if company.scope == "SHARED":
            return company
        if credentials is not None:
            user = get_current_user(credentials, db)
            if company.owner_user_id == user.id:
                return company
    raise HTTPException(404, "Company profile not found")


class ForecastResponse(BaseModel):
    run: ForecastRunSummary | None
    history: list[HistoricalPoint]
    points: list[ForecastPointResponse]
    holdout_absolute_error: Decimal | None = None
    warning: str | None = None


def metric_history(
    db: Session, company_id: UUID, start: date | None, end: date | None,
    codes: list[str] | None, frequency: Frequency | None = None,
) -> list[MetricResult]:
    if start and end and start > end:
        raise HTTPException(422, "start cannot be after end")
    query = (
        select(MetricResult)
        .join(MetricRun, MetricRun.id == MetricResult.metric_run_id)
        .outerjoin(FinancialReport, FinancialReport.id == MetricRun.report_id)
        .outerjoin(DataSource, DataSource.id == FinancialReport.data_source_id)
        .where(MetricRun.company_profile_id == company_id, MetricRun.status == "COMPLETED")
        .order_by(MetricResult.period_end, MetricResult.metric_code,
                  func.coalesce(DataSource.source_code == "VNSTOCK", False),
                  MetricRun.finished_at.desc().nulls_last(), MetricRun.id.desc())
    )
    if frequency:
        query = query.where(
            FinancialReport.report_type == frequency
        )
    if start:
        query = query.where(MetricResult.period_end >= start)
    if end:
        query = query.where(MetricResult.period_end <= end)
    if codes:
        query = query.where(MetricResult.metric_code.in_(codes))
    results = {}
    for result in db.scalars(query):
        results.setdefault((result.period_end, result.metric_code), result)
    return list(results.values())


@router.get("/{company_id}/metrics", response_model=list[MetricResultResponse])
def historical_metrics(
    company: CompanyProfile = Depends(accessible_company),
    db: Session = Depends(get_db),
    start: date | None = None,
    end: date | None = None,
    codes: list[str] | None = Query(default=None),
    frequency: Frequency | None = None,
):
    return metric_history(db, company.id, start, end, codes, frequency)


@router.get("/{company_id}/metrics.csv")
def export_metrics(
    company: CompanyProfile = Depends(accessible_company),
    db: Session = Depends(get_db),
    start: date | None = None,
    end: date | None = None,
    codes: list[str] | None = Query(default=None),
    frequency: Frequency | None = None,
):
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["period_end", "metric_code", "value", "unit", "status", "formula_version"])
    def spreadsheet_text(value: str) -> str:
        if value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    for item in metric_history(db, company.id, start, end, codes, frequency):
        writer.writerow([item.period_end, spreadsheet_text(item.metric_code), item.value, spreadsheet_text(item.unit),
                         item.result_status, item.formula_version])
    return Response(output.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="metrics.csv"'})


@router.get("/{company_id}/metrics.xlsx")
def export_metrics_excel(
    company: CompanyProfile = Depends(accessible_company),
    db: Session = Depends(get_db),
    start: date | None = None,
    end: date | None = None,
    codes: list[str] | None = Query(default=None),
    frequency: Frequency | None = None,
):
    try:
        from openpyxl import Workbook
        from openpyxl.cell import WriteOnlyCell
    except ImportError as exc:
        raise HTTPException(503, "Excel support requires openpyxl") from exc
    items = metric_history(db, company.id, start, end, codes, frequency)
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Metrics")
    sheet.append(["period_end", "metric_code", "value", "unit", "status", "formula_version"])
    for item in items:
        # Preserve decimal precision and prevent formula evaluation for exported strings.
        row = [item.period_end.isoformat(), item.metric_code,
               str(item.value) if item.value is not None else None, item.unit,
               item.result_status, item.formula_version]
        cells = []
        for value in row:
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                cell.data_type = "s"
            cells.append(cell)
        sheet.append(cells)
    output = BytesIO()
    workbook.save(output)
    return Response(
        output.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="metrics.xlsx"'},
    )


@router.get("/{company_id}/statements/{code}", response_model=list[HistoricalPoint])
def historical_statements(
    code: Target,
    frequency: Frequency = "ANNUAL",
    company: CompanyProfile = Depends(accessible_company),
    db: Session = Depends(get_db),
):
    series = approved_observations(db, company.id, frequency, code)
    if not series:
        return []
    points = []
    period = next(iter(series.values())).period_end
    for slot in range(min(series), max(series) + 1):
        point = series.get(slot, HistoricalPoint(period_end=period, value=None, unit=None))
        points.append(point)
        period = next_period(point.period_end, frequency)
    return points


@router.post("/{company_id}/forecasts", response_model=ForecastResponse)
def create_forecast(
    frequency: Frequency = "ANNUAL",
    code: Target = "NET_REVENUE",
    horizon_periods: int = Query(default=1, ge=1, le=8),
    company: CompanyProfile = Depends(accessible_company),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    db.execute(select(CompanyProfile.id).where(CompanyProfile.id == company.id).with_for_update())
    series = approved_observations(db, company.id, frequency, code)
    history = list(series.values())
    consecutive = len(series) >= 3 and max(series) - min(series) + 1 == len(series)
    regular_dates = all(
        next_period(left.period_end, frequency) == right.period_end
        for left, right in zip(history, history[1:])
    )
    if not consecutive or not regular_dates or len({point.unit for point in history}) != 1:
        return ForecastResponse(run=None, history=history, points=[],
                                warning="Cần ít nhất 3 kỳ báo cáo liên tiếp có số liệu đã duyệt, cùng đơn vị, để tạo dự báo.")
    values = [point.value for point in history if point.value is not None]
    error = abs(forecast_drift(values[:-1]) - values[-1])
    slope = (values[-1] - values[0]) / (len(values) - 1)
    predictions = [values[-1] + slope * step for step in range(1, horizon_periods + 1)]
    numeric_limit = Decimal("999999999999999999.999999")
    if any(abs(prediction) + error >= numeric_limit for prediction in predictions):
        return ForecastResponse(run=None, history=history, points=[],
                                warning="Forecast exceeds the supported numeric range.")
    run = ForecastRun(
        company_profile_id=company.id, target_metric_code=code,
        algorithm_name="Drift", model_version="1", frequency=frequency,
        horizon_periods=horizon_periods, training_period_end=history[-1].period_end,
        status="COMPLETED",
        training_snapshot={
            "history": [point.model_dump(mode="json") for point in history],
            "holdout_absolute_error": str(error),
        },
        warning="Range uses one holdout error and is descriptive, with no calibrated coverage.",
    )
    db.add(run)
    db.flush()
    points = []
    period_end = run.training_period_end
    for step, prediction in enumerate(predictions, start=1):
        period_end = next_period(period_end, frequency)
        point = ForecastPoint(
            forecast_run_id=run.id, step_number=step,
            forecast_period_end=period_end,
            predicted_value=prediction, lower_bound=prediction - error,
            upper_bound=prediction + error,
        )
        db.add(point)
        points.append(point)
    db.commit()
    return ForecastResponse(run=ForecastRunSummary.model_validate(run), history=history,
                            points=[ForecastPointResponse.model_validate(point) for point in points],
                            holdout_absolute_error=error, warning=run.warning)


@router.get("/{company_id}/forecasts", response_model=list[ForecastRunSummary])
def list_forecasts(
    frequency: Frequency | None = None,
    code: Target | None = None,
    company: CompanyProfile = Depends(accessible_company),
    db: Session = Depends(get_db),
):
    query = select(ForecastRun).where(ForecastRun.company_profile_id == company.id)
    if frequency is not None:
        query = query.where(ForecastRun.frequency == frequency)
    if code is not None:
        query = query.where(ForecastRun.target_metric_code == code)
    return list(db.scalars(query.order_by(ForecastRun.created_at.desc(), ForecastRun.id.desc())))


@router.get("/{company_id}/forecasts/{run_id}", response_model=ForecastDetailsResponse)
def forecast_details(
    run_id: UUID,
    company: CompanyProfile = Depends(accessible_company),
    db: Session = Depends(get_db),
):
    run = db.get(ForecastRun, run_id)
    if run is None or run.company_profile_id != company.id:
        raise HTTPException(404, "Forecast run not found")
    points = list(db.scalars(select(ForecastPoint).where(
        ForecastPoint.forecast_run_id == run.id
    ).order_by(ForecastPoint.step_number)))
    series = approved_observations(db, company.id, run.frequency, run.target_metric_code)
    actual = {point.period_end: point for point in series.values()}
    history = [point for point in series.values() if point.period_end <= run.training_period_end]
    if run.training_snapshot:
        history = [HistoricalPoint.model_validate(point) for point in run.training_snapshot["history"]]
    comparisons = []
    training_unit = history[-1].unit if history else None
    for point in points:
        observation = actual.get(point.forecast_period_end)
        value = observation.value if observation else None
        unit = observation.unit if observation else None
        error = None
        if value is not None and unit == training_unit:
            error = abs(point.predicted_value - value)
        comparisons.append({
            "period_end": point.forecast_period_end, "actual_value": value,
            "actual_unit": unit, "absolute_error": error,
            "source_report_id": observation.source_report_id if observation else None,
            "source_page": observation.source_page if observation else None,
            "source_code": observation.source_code if observation else None,
        })
    return {
        "run": ForecastRunSummary.model_validate(run),
        "points": [ForecastPointResponse.model_validate(point) for point in points],
        "history": history,
        "actuals": comparisons,
        "holdout_absolute_error": (run.training_snapshot or {}).get("holdout_absolute_error"),
    }


@router.get("/{company_id}/metrics/{result_id}/inputs")
def metric_sources(
    result_id: UUID,
    company: CompanyProfile = Depends(accessible_company),
    db: Session = Depends(get_db),
):
    result = db.scalar(select(MetricResult).join(
        MetricRun, MetricRun.id == MetricResult.metric_run_id
    ).where(
        MetricResult.id == result_id, MetricRun.company_profile_id == company.id,
        MetricRun.status == "COMPLETED",
    ))
    if result is None:
        raise HTTPException(404, "Metric result not found")
    rows = db.execute(
        select(MetricInput, StatementItem, FinancialReport, DataSource.source_code)
        .join(StatementItem, StatementItem.id == MetricInput.statement_item_id)
        .join(FinancialReport, FinancialReport.id == StatementItem.report_id)
        .outerjoin(DataSource, DataSource.id == FinancialReport.data_source_id)
        .where(MetricInput.metric_result_id == result.id, FinancialReport.company_profile_id == company.id)
        .order_by(MetricInput.display_order)
    ).all()
    formula = METRIC_FORMULAS.get(result.metric_code)
    if result.metric_code == "QUICK_RATIO" and (
        result.formula_version == "financial-ratios-v1"
        or not any(source.input_role == "inventory" for source, _, _, _ in rows)
    ):
        formula = QUICK_RATIO_COMPONENTS_FORMULA
    return {
        "result": MetricResultResponse.model_validate(result),
        "formula": formula,
        "inputs": [
            {
                "role": source.input_role,
                "item": StatementItemResponse.model_validate(item),
                "report_id": report.id,
                "report_filename": report.original_filename,
                "source_code": source_code,
                "source": f"/api/v1/analytics/{company.id}/reports/{report.id}/file" if source_code != "VNSTOCK" else None,
            }
            for source, item, report, source_code in rows
        ],
    }
