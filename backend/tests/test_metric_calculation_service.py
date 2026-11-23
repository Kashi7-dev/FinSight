from decimal import Decimal

from app.services.metric_calculation_service import divide_metric
from app.services.metric_calculation_service import (
    calculate_financial_metrics,
)

def test_divide_metric_calculates_ratio():
    result = divide_metric(
        Decimal("120"),
        Decimal("40"),
    )

    assert result.value == Decimal("3")
    assert result.result_status == "CALCULATED"


def test_divide_metric_reports_missing_data():
    result = divide_metric(
        None,
        Decimal("40"),
    )

    assert result.value is None
    assert result.result_status == "INSUFFICIENT_DATA"


def test_divide_metric_reports_zero_denominator():
    result = divide_metric(
        Decimal("120"),
        Decimal("0"),
    )

    assert result.value is None
    assert result.result_status == "NOT_APPLICABLE"
    
def test_calculate_financial_metrics():
    current = {
        "CURRENT_ASSETS": Decimal("120"),
        "CURRENT_LIABILITIES": Decimal("60"),
        "CASH_EQUIVALENTS": Decimal("15"),
        "SHORT_TERM_INVESTMENTS": Decimal("5"),
        "SHORT_TERM_RECEIVABLES": Decimal("10"),
        "GROSS_PROFIT": Decimal("40"),
        "NET_REVENUE": Decimal("100"),
        "CONSOLIDATED_NET_INCOME": Decimal("20"),
        "TOTAL_LIABILITIES": Decimal("100"),
        "TOTAL_ASSETS": Decimal("200"),
        "TOTAL_EQUITY": Decimal("100"),
    }
    opening = {
        "TOTAL_ASSETS": Decimal("150"),
        "TOTAL_EQUITY": Decimal("80"),
    }

    results = calculate_financial_metrics(current, opening)

    assert results["CURRENT_RATIO"].value == Decimal("2")
    assert results["QUICK_RATIO"].value == Decimal("0.5")
    assert results["GROSS_PROFIT_MARGIN"].value == Decimal("40")
    assert results["NET_PROFIT_MARGIN"].value == Decimal("20")
    assert results["LIABILITIES_TO_ASSETS"].value == Decimal("50")
    assert results["LIABILITIES_TO_EQUITY"].value == Decimal("1")
    assert results["ROA"].value == (
        Decimal("20") / Decimal("175") * Decimal("100")
    )
    assert results["ROE"].value == (
        Decimal("20") / Decimal("90") * Decimal("100")
    )


def test_roa_and_roe_need_opening_balances():
    current = {
        "CONSOLIDATED_NET_INCOME": Decimal("20"),
        "TOTAL_ASSETS": Decimal("200"),
        "TOTAL_EQUITY": Decimal("100"),
    }

    results = calculate_financial_metrics(current)

    assert results["ROA"].value is None
    assert results["ROA"].result_status == "INSUFFICIENT_DATA"
    assert results["ROE"].value is None
    assert results["ROE"].result_status == "INSUFFICIENT_DATA"