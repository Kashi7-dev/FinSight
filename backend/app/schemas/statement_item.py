from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator


MetricInputCode = Literal[
    "CURRENT_ASSETS",
    "CURRENT_LIABILITIES",
    "CASH_EQUIVALENTS",
    "SHORT_TERM_INVESTMENTS",
    "SHORT_TERM_RECEIVABLES",
    "GROSS_PROFIT",
    "NET_REVENUE",
    "CONSOLIDATED_NET_INCOME",
    "TOTAL_LIABILITIES",
    "TOTAL_ASSETS",
    "TOTAL_EQUITY",
]


class StatementItemResponse(BaseModel):
    id: UUID
    statement_type: Literal[
        "BALANCE_SHEET",
        "INCOME_STATEMENT",
        "CASH_FLOW",
    ]
    period_end: date
    item_code: str | None
    normalized_code: str | None
    raw_label: str
    raw_value_text: str | None
    value: Decimal | None
    unit: str
    value_status: Literal[
        "PRESENT",
        "MISSING",
        "NOT_APPLICABLE",
        "NOT_DISCLOSED",
        "EXTRACTION_FAILED",
    ]
    source_page: int | None
    extraction_confidence: Decimal | None
    review_status: Literal[
        "PENDING_REVIEW",
        "APPROVED",
        "REJECTED",
    ]

    model_config = ConfigDict(from_attributes=True)


class StatementItemCorrection(BaseModel):
    raw_label: str | None = None
    normalized_code: MetricInputCode | None = None
    raw_value_text: str | None = None
    value: Decimal | None = None
    unit: str | None = None
    value_status: Literal[
        "PRESENT",
        "MISSING",
        "NOT_APPLICABLE",
        "NOT_DISCLOSED",
        "EXTRACTION_FAILED",
    ] | None = None

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_correction(self):
        provided_fields = self.model_fields_set

        if not provided_fields:
            raise ValueError("Provide at least one field to correct.")

        if ("value" in provided_fields) != (
            "value_status" in provided_fields
        ):
            raise ValueError(
                "When changing value, provide value_status too."
            )

        if "raw_label" in provided_fields:
            if self.raw_label is None or not self.raw_label.strip():
                raise ValueError("raw_label cannot be blank.")

        if "unit" in provided_fields:
            if self.unit is None or not self.unit.strip():
                raise ValueError("unit cannot be blank.")

        if "value_status" in provided_fields:
            if self.value_status == "PRESENT" and self.value is None:
                raise ValueError(
                    "A PRESENT item must have a numeric value."
                )

            if self.value_status != "PRESENT" and self.value is not None:
                raise ValueError(
                    "A non-PRESENT item must have a null value."
                )

        return self


class StatementItemReviewDecision(BaseModel):
    review_status: Literal["APPROVED", "REJECTED"]

    model_config = ConfigDict(extra="forbid")
