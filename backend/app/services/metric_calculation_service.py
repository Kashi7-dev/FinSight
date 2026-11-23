from collections.abc import Mapping
from decimal import Decimal
from typing import Literal, NamedTuple


MetricStatus = Literal[
    "CALCULATED",
    "INSUFFICIENT_DATA",
    "NOT_APPLICABLE",
    "ERROR",
]


class MetricCalculation(NamedTuple):
    value: Decimal | None
    result_status: MetricStatus


METRIC_UNITS = {
    "CURRENT_RATIO": "x",
    "QUICK_RATIO": "x",
    "GROSS_PROFIT_MARGIN": "%",
    "NET_PROFIT_MARGIN": "%",
    "LIABILITIES_TO_ASSETS": "%",
    "LIABILITIES_TO_EQUITY": "x",
    "ROA": "%",
    "ROE": "%",
}


def divide_metric(
    numerator: Decimal | None,
    denominator: Decimal | None,
    *,
    multiplier: Decimal = Decimal("1"),
) -> MetricCalculation:
    if numerator is None or denominator is None:
        return MetricCalculation(None, "INSUFFICIENT_DATA")

    if denominator == 0:
        return MetricCalculation(None, "NOT_APPLICABLE")

    return MetricCalculation(
        numerator / denominator * multiplier,
        "CALCULATED",
    )


def _sum_required(
    values: Mapping[str, Decimal | None],
    codes: tuple[str, ...],
) -> Decimal | None:
    components = [values.get(code) for code in codes]

    if any(value is None for value in components):
        return None

    return sum(components, Decimal("0"))


def _average(
    beginning: Decimal | None,
    ending: Decimal | None,
) -> Decimal | None:
    if beginning is None or ending is None:
        return None

    return (beginning + ending) / Decimal("2")


def calculate_financial_metrics(
    current_values: Mapping[str, Decimal | None],
    opening_values: Mapping[str, Decimal | None] | None = None,
) -> dict[str, MetricCalculation]:
    """Tính 8 chỉ số cho một kỳ.

    current_values chứa số cuối kỳ và các khoản mục kết quả kinh doanh.
    opening_values chứa số đầu kỳ, dùng cho ROA và ROE.
    """
    opening_values = opening_values or {}
    hundred = Decimal("100")

    quick_assets = _sum_required(
        current_values,
        (
            "CASH_EQUIVALENTS",
            "SHORT_TERM_INVESTMENTS",
            "SHORT_TERM_RECEIVABLES",
        ),
    )

    average_assets = _average(
        opening_values.get("TOTAL_ASSETS"),
        current_values.get("TOTAL_ASSETS"),
    )
    average_equity = _average(
        opening_values.get("TOTAL_EQUITY"),
        current_values.get("TOTAL_EQUITY"),
    )

    net_income = current_values.get("CONSOLIDATED_NET_INCOME")
    net_revenue = current_values.get("NET_REVENUE")
    total_liabilities = current_values.get("TOTAL_LIABILITIES")

    return {
        "CURRENT_RATIO": divide_metric(
            current_values.get("CURRENT_ASSETS"),
            current_values.get("CURRENT_LIABILITIES"),
        ),
        "QUICK_RATIO": divide_metric(
            quick_assets,
            current_values.get("CURRENT_LIABILITIES"),
        ),
        "GROSS_PROFIT_MARGIN": divide_metric(
            current_values.get("GROSS_PROFIT"),
            net_revenue,
            multiplier=hundred,
        ),
        "NET_PROFIT_MARGIN": divide_metric(
            net_income,
            net_revenue,
            multiplier=hundred,
        ),
        "LIABILITIES_TO_ASSETS": divide_metric(
            total_liabilities,
            current_values.get("TOTAL_ASSETS"),
            multiplier=hundred,
        ),
        "LIABILITIES_TO_EQUITY": divide_metric(
            total_liabilities,
            current_values.get("TOTAL_EQUITY"),
        ),
        "ROA": divide_metric(
            net_income,
            average_assets,
            multiplier=hundred,
        ),
        "ROE": divide_metric(
            net_income,
            average_equity,
            multiplier=hundred,
        ),
    }