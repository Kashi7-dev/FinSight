from datetime import date, datetime
from uuid import UUID
from decimal import Decimal
from pydantic import BaseModel, ConfigDict


class ForecastRunSummary(BaseModel):
    id: UUID
    target_metric_code: str
    algorithm_name: str
    model_version: str
    frequency: str
    horizon_periods: int
    training_period_end: date
    status: str
    warning: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
    
class ForecastPointResponse(BaseModel):
    id: UUID
    step_number: int
    forecast_period_end: date
    predicted_value: Decimal
    lower_bound: Decimal | None
    upper_bound: Decimal | None

    model_config = ConfigDict(from_attributes=True)


class HistoricalPoint(BaseModel):
    period_end: date
    value: Decimal | None
    unit: str | None
    source_report_id: UUID | None = None
    source_report_year: int | None = None
    source_page: int | None = None
    source_code: str | None = None
    is_comparative: bool = False


class ForecastActualComparison(BaseModel):
    period_end: date
    actual_value: Decimal | None
    actual_unit: str | None
    absolute_error: Decimal | None
    source_report_id: UUID | None = None
    source_page: int | None = None
    source_code: str | None = None


class ForecastDetailsResponse(BaseModel):
    run: ForecastRunSummary
    points: list[ForecastPointResponse]
    history: list["HistoricalPoint"]
    actuals: list[ForecastActualComparison]
    holdout_absolute_error: Decimal | None = None
