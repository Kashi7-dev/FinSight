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
    "REVENUE_GROWTH": "%",
    "NET_INCOME_GROWTH": "%",
    "OPERATING_MARGIN": "%",
    "INTEREST_COVERAGE": "x",
    "ASSET_TURNOVER": "x",
    "OPERATING_CASH_FLOW": "currency",
    "FREE_CASH_FLOW": "currency",
    "CURRENT_RATIO": "x",
    "QUICK_RATIO": "x",
    "GROSS_PROFIT_MARGIN": "%",
    "NET_PROFIT_MARGIN": "%",
    "LIABILITIES_TO_ASSETS": "%",
    "LIABILITIES_TO_EQUITY": "x",
    "ROA": "%",
    "ROE": "%",
}


METRIC_FORMULAS = {
    "CURRENT_RATIO": "Current assets / Current liabilities",
    "QUICK_RATIO": "(Current assets - Inventory) / Current liabilities",
    "GROSS_PROFIT_MARGIN": "Gross profit / Net revenue * 100",
    "NET_PROFIT_MARGIN": "Net income / Net revenue * 100",
    "LIABILITIES_TO_ASSETS": "Total liabilities / Total assets * 100",
    "LIABILITIES_TO_EQUITY": "Total liabilities / Total equity",
    "ROA": "Net income / Average total assets * 100",
    "ROE": "Net income / Average total equity * 100",
    "REVENUE_GROWTH": "(Net revenue - Prior net revenue) / Prior net revenue * 100",
    "NET_INCOME_GROWTH": "(Net income - Prior net income) / Prior net income * 100",
    "OPERATING_MARGIN": "Operating income / Net revenue * 100",
    "INTEREST_COVERAGE": "(Profit before tax + Interest expense) / Interest expense",
    "ASSET_TURNOVER": "Net revenue / Average total assets",
    "OPERATING_CASH_FLOW": "Operating cash flow",
    "FREE_CASH_FLOW": "Operating cash flow - Absolute capital expenditure",
}
QUICK_RATIO_COMPONENTS_FORMULA = (
    "(Cash equivalents + Short-term investments + Short-term receivables) / Current liabilities"
)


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


def difference(left: Decimal | None, right: Decimal | None) -> Decimal | None:
    if left is None or right is None:
        return None
    return left - right


def calculate_financial_metrics(
    current_values: Mapping[str, Decimal | None],
    opening_values: Mapping[str, Decimal | None] | None = None,
) -> dict[str, MetricCalculation]:
    """Tính các chỉ số tài chính cho một kỳ.

    current_values chứa số cuối kỳ và các khoản mục kết quả kinh doanh.
    opening_values chứa số đầu kỳ, dùng cho ROA và ROE.
    """
    opening_values = opening_values or {}
    hundred = Decimal("100")
    prior_revenue = opening_values.get("NET_REVENUE")
    prior_income = opening_values.get("CONSOLIDATED_NET_INCOME")
    operating_cash = current_values.get("OPERATING_CASH_FLOW")
    capex = current_values.get("CAPITAL_EXPENDITURE")
    interest = current_values.get("INTEREST_EXPENSE")
    ebit = _sum_required(current_values, ("PROFIT_BEFORE_TAX", "INTEREST_EXPENSE"))

    quick_assets = _sum_required(
        current_values,
        (
            "CASH_EQUIVALENTS",
            "SHORT_TERM_INVESTMENTS",
            "SHORT_TERM_RECEIVABLES",
        ),
    )

    inventory = current_values.get("INVENTORY")
    if inventory is not None:
        quick_assets = difference(current_values.get("CURRENT_ASSETS"), inventory)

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
        "REVENUE_GROWTH": divide_metric(
            difference(net_revenue, prior_revenue), prior_revenue, multiplier=hundred,
        ),
        "NET_INCOME_GROWTH": divide_metric(
            difference(net_income, prior_income), prior_income, multiplier=hundred,
        ),
        "OPERATING_MARGIN": divide_metric(
            current_values.get("OPERATING_INCOME"), net_revenue, multiplier=hundred,
        ),
        "INTEREST_COVERAGE": divide_metric(ebit, interest),
        "ASSET_TURNOVER": divide_metric(net_revenue, average_assets),
        "OPERATING_CASH_FLOW": divide_metric(operating_cash, Decimal(1)),
        "FREE_CASH_FLOW": divide_metric(
            difference(operating_cash, abs(capex) if capex is not None else None),
            Decimal(1),
        ),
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
