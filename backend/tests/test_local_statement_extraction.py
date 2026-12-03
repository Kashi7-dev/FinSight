from datetime import date
from decimal import Decimal

import pytest

from app.services.local_statement_extraction import _page_candidates


def read(line, *, header="Item  Code    31/12/2024     31/12/2025", unit="Unit: VND"):
    return _page_candidates(
        "\n".join(("INCOME STATEMENT", unit, header, line)), 5, "INCOME_STATEMENT",
        date(2025, 12, 31), date(2025, 1, 1), True,
    )


def test_period_order_negative_amounts_and_zero_are_preserved():
    rows = read("Net revenue    10     (123.456)     0")
    assert [(row.period_end.year, row.value, row.value_status) for row in rows] == [
        (2024, Decimal(-123456), "PRESENT"), (2025, Decimal(0), "PRESENT"),
    ]
    assert all(row.source_page == 5 and row.normalized_code == "NET_REVENUE" for row in rows)


def test_dash_is_missing_instead_of_zero():
    rows = read("Net revenue    10     —     1.234")
    assert rows[0].value is None and rows[0].value_status == "MISSING"
    assert rows[1].value == 1234


@pytest.mark.parametrize(("line", "header", "unit"), [
    ("Net revenue    11     9.000    5.000", "Item Code 31/12/2024 31/12/2025", "Unit: VND"),
    ("Net revenue    10     9.99     5.000", "Item Code 31/12/2024 31/12/2025", "Unit: VND"),
    ("Net revenue    10     9.000    5.000", "Item Code 31/12/2023 31/12/2024", "Unit: VND"),
    ("Net revenue    10     9.000    5.000", "Item Code 31/12/2024 31/12/2025", "Unit: USD"),
    ("Net revenue    10     9.000", "Item Code 31/12/2024 31/12/2025", "Unit: VND"),
])
def test_ambiguous_or_contradictory_rows_are_not_saved(line, header, unit):
    assert read(line, header=header, unit=unit) == []
