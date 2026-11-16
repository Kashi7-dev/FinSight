from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


StatementType = Literal[
    "BALANCE_SHEET",
    "INCOME_STATEMENT",
    "CASH_FLOW",
]

ValueStatus = Literal[
    "PRESENT",
    "MISSING",
    "NOT_APPLICABLE",
    "NOT_DISCLOSED",
    "EXTRACTION_FAILED",
]


class FinancialItemCandidate(BaseModel):
    """Một khoản mục tài chính do LLM đề xuất."""

    model_config = ConfigDict(extra="forbid")

    statement_type: StatementType
    period_end: date

    # Tên/mã đúng như xuất hiện trên báo cáo.
    item_code: str | None = None
    raw_label: str = Field(min_length=1, max_length=500)
    raw_value_text: str | None = None

    # Giá trị chuẩn hóa LLM đề xuất.
    normalized_code: str | None = None
    value: Decimal | None = None
    unit: str = Field(min_length=1, max_length=30)
    value_status: ValueStatus

    # Bằng chứng để người dùng đối chiếu với báo cáo gốc.
    source_page: int = Field(gt=0)
    evidence: str = Field(min_length=1)

    # Mức tin cậy do LLM đề xuất; đây không phải bảo đảm chính xác.
    confidence: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def validate_value_status(self):
        if self.value_status == "PRESENT" and self.value is None:
            raise ValueError(
                "value is required when value_status is PRESENT"
            )

        if self.value_status != "PRESENT" and self.value is not None:
            raise ValueError(
                "value must be null unless value_status is PRESENT"
            )

        return self


class FinancialExtractionResult(BaseModel):
    """Kết quả LLM trích xuất từ một hoặc nhiều trang."""

    model_config = ConfigDict(extra="forbid")

    items: list[FinancialItemCandidate]
    warnings: list[str] = Field(default_factory=list)