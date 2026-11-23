from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class MetricResultResponse(BaseModel):
    id: UUID
    metric_run_id: UUID
    metric_code: str
    period_end: date
    value: Decimal | None
    unit: str
    result_status: str
    formula_version: str
    explanation: str | None

    model_config = ConfigDict(from_attributes=True)
class MetricInputResponse(BaseModel):
    id: UUID
    metric_result_id: UUID
    statement_item_id: UUID
    input_role: str
    display_order: int

    normalized_code: str | None
    raw_label: str
    raw_value_text: str | None
    value: Decimal | None
    unit: str
    value_status: str
    statement_type: str
    period_end: date
    source_page: int | None