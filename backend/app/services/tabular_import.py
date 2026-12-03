import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO
from typing import Literal
from zipfile import ZipFile

from pydantic import BaseModel, Field

from app.services.statement_item_normalizer import normalize_financial_item_code


class ImportedItem(BaseModel):
    statement_type: Literal["BALANCE_SHEET", "INCOME_STATEMENT", "CASH_FLOW"]
    period_end: date
    raw_label: str = Field(min_length=1, max_length=500, pattern=r"\S")
    raw_value_text: str | None = Field(default=None, max_length=100)
    unit: str = Field(min_length=1, max_length=30, pattern=r"\S")
    value_status: Literal["PRESENT", "MISSING", "NOT_APPLICABLE", "NOT_DISCLOSED", "EXTRACTION_FAILED"] = "PRESENT"
    value: str | None = Field(default=None, max_length=100)


def parse_table(content: bytes, extension: str) -> list[tuple[int, ImportedItem]]:
    if extension == ".csv":
        table = csv.reader(StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
        return parse_rows(table)

    from openpyxl import load_workbook

    with ZipFile(BytesIO(content)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > 80 * 1024 * 1024:
            raise ValueError("Expanded workbook exceeds the 80 MB limit")
    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    try:
        return parse_rows(workbook.worksheets[0].values)
    finally:
        workbook.close()


def parse_rows(table) -> list[tuple[int, ImportedItem]]:
    rows = iter(table)
    header = [str(cell).strip().casefold() for cell in next(rows, ())]
    required = {"statement_type", "period_end", "raw_label", "unit", "value"}
    if not required.issubset(header) or len(header) != len(set(header)):
        raise ValueError("Required unique headers: statement_type, period_end, raw_label, unit, value")
    items = []
    for number, cells in enumerate(rows, 2):
        if number > 10001:
            raise ValueError("Reports can contain at most 10000 data rows")
        if not any(cell is not None and cell != "" for cell in cells):
            continue
        if len(cells) != len(header):
            raise ValueError(f"Row {number} does not match the header width")
        fields = {}
        for column, cell in zip(header, cells):
            if cell is not None and cell != "":
                fields[column] = str(cell.date() if isinstance(cell, datetime) else cell).strip()
        try:
            item = ImportedItem.model_validate(fields)
            statement_fields(item)
        except ValueError as exc:
            raise ValueError(f"Invalid statement data in row {number}") from exc
        items.append((number, item))
    if not items:
        raise ValueError("Report has no statement rows")
    return items


def statement_fields(item: ImportedItem) -> dict:
    value = None
    original = item.raw_value_text or item.value
    if item.value_status == "PRESENT":
        if item.value is None:
            raise ValueError("PRESENT requires a value")
        raw = item.value.strip()
        if raw.startswith("(") and raw.endswith(")"):
            raw = "-" + raw[1:-1]
        try:
            value = Decimal(raw)
        except InvalidOperation as exc:
            raise ValueError("Use a decimal point and omit grouping separators") from exc
        if not value.is_finite() or abs(value) >= Decimal("1e18") or value.as_tuple().exponent < -6:
            raise ValueError("Value exceeds the supported numeric range or precision")
    elif item.value is not None:
        raise ValueError("A non-PRESENT item must have an empty value")
    return {
        "statement_type": item.statement_type, "period_end": item.period_end,
        "raw_label": item.raw_label, "raw_value_text": original,
        "unit": item.unit, "value_status": item.value_status, "value": value,
        "normalized_code": normalize_financial_item_code(item.raw_label),
        "review_status": "PENDING_REVIEW",
    }
