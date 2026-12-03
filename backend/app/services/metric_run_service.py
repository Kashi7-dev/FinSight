from datetime import datetime, timezone, date
from decimal import Decimal

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models.financial_report import FinancialReport
from app.models.metric_input import MetricInput
from app.models.metric_result import MetricResult
from app.models.metric_run import MetricRun
from app.models.statement_item import StatementItem
from app.services.statement_item_normalizer import resolve_approved_item_code
from app.services.metric_calculation_service import (
    METRIC_UNITS,
    MetricCalculation,
    calculate_financial_metrics,
)


FORMULA_SET_VERSION = "financial-ratios-v2"

# Mỗi bộ ba gồm: vai trò đầu vào, mã khoản mục, kỳ lấy dữ liệu.
# CURRENT là kỳ kết thúc của báo cáo; OPENING là kỳ so sánh trước đó.
METRIC_INPUT_SPECS = {
    "REVENUE_GROWTH": (
        ("current_revenue", "NET_REVENUE", "CURRENT"),
        ("previous_revenue", "NET_REVENUE", "PREVIOUS"),
    ),
    "NET_INCOME_GROWTH": (
        ("current_income", "CONSOLIDATED_NET_INCOME", "CURRENT"),
        ("previous_income", "CONSOLIDATED_NET_INCOME", "PREVIOUS"),
    ),
    "OPERATING_MARGIN": (
        ("operating_income", "OPERATING_INCOME", "CURRENT"),
        ("net_revenue", "NET_REVENUE", "CURRENT"),
    ),
    "INTEREST_COVERAGE": (
        ("profit_before_tax", "PROFIT_BEFORE_TAX", "CURRENT"),
        ("interest_expense", "INTEREST_EXPENSE", "CURRENT"),
    ),
    "ASSET_TURNOVER": (
        ("net_revenue", "NET_REVENUE", "CURRENT"),
        ("opening_total_assets", "TOTAL_ASSETS", "OPENING"),
        ("closing_total_assets", "TOTAL_ASSETS", "CURRENT"),
    ),
    "OPERATING_CASH_FLOW": (
        ("operating_cash_flow", "OPERATING_CASH_FLOW", "CURRENT"),
    ),
    "FREE_CASH_FLOW": (
        ("operating_cash_flow", "OPERATING_CASH_FLOW", "CURRENT"),
        ("capital_expenditure", "CAPITAL_EXPENDITURE", "CURRENT"),
    ),
    "CURRENT_RATIO": (
        ("current_assets", "CURRENT_ASSETS", "CURRENT"),
        ("current_liabilities", "CURRENT_LIABILITIES", "CURRENT"),
    ),
    "QUICK_RATIO": (
        ("cash_equivalents", "CASH_EQUIVALENTS", "CURRENT"),
        ("short_term_investments", "SHORT_TERM_INVESTMENTS", "CURRENT"),
        ("short_term_receivables", "SHORT_TERM_RECEIVABLES", "CURRENT"),
        ("current_liabilities", "CURRENT_LIABILITIES", "CURRENT"),
    ),
    "GROSS_PROFIT_MARGIN": (
        ("gross_profit", "GROSS_PROFIT", "CURRENT"),
        ("net_revenue", "NET_REVENUE", "CURRENT"),
    ),
    "NET_PROFIT_MARGIN": (
        ("consolidated_net_income", "CONSOLIDATED_NET_INCOME", "CURRENT"),
        ("net_revenue", "NET_REVENUE", "CURRENT"),
    ),
    "LIABILITIES_TO_ASSETS": (
        ("total_liabilities", "TOTAL_LIABILITIES", "CURRENT"),
        ("total_assets", "TOTAL_ASSETS", "CURRENT"),
    ),
    "LIABILITIES_TO_EQUITY": (
        ("total_liabilities", "TOTAL_LIABILITIES", "CURRENT"),
        ("total_equity", "TOTAL_EQUITY", "CURRENT"),
    ),
    "ROA": (
        ("consolidated_net_income", "CONSOLIDATED_NET_INCOME", "CURRENT"),
        ("opening_total_assets", "TOTAL_ASSETS", "OPENING"),
        ("closing_total_assets", "TOTAL_ASSETS", "CURRENT"),
    ),
    "ROE": (
        ("consolidated_net_income", "CONSOLIDATED_NET_INCOME", "CURRENT"),
        ("opening_total_equity", "TOTAL_EQUITY", "OPENING"),
        ("closing_total_equity", "TOTAL_EQUITY", "CURRENT"),
    ),
}


def _item_value(item: StatementItem | None) -> Decimal | None:
    if item is None or item.value_status != "PRESENT":
        return None

    return item.value


_PREFERRED_AGGREGATE_ITEM_CODES = {
    # Vietnamese statement codes 140 and 400 are the parent totals; 141 and 410 are details.
    "INVENTORY": "140",
    "TOTAL_EQUITY": "400",
}


def _select_metric_item(code: str, candidates: list[StatementItem]) -> StatementItem:
    """Choose the accounting subtotal when a report repeats its label on detail rows."""
    if len(candidates) == 1:
        return candidates[0]

    preferred_code = _PREFERRED_AGGREGATE_ITEM_CODES.get(code)
    preferred = [
        item
        for item in candidates
        if item.item_code and item.item_code.strip() == preferred_code
    ] if preferred_code else []
    if len(preferred) == 1:
        return preferred[0]

    signatures = {
        (item.statement_type, item.value_status, item.value, item.unit.strip().casefold())
        for item in candidates
    }
    if len(signatures) == 1:
        return sorted(
            candidates,
            key=lambda item: (
                item.item_code != preferred_code,
                item.source_page or 0,
                item.item_code or "",
                str(item.id),
            ),
        )[0]

    item_codes = ", ".join(sorted(item.item_code or "không có mã" for item in candidates))
    raise ValueError(
        f"Có nhiều khoản mục đã duyệt cho {code} nhưng không xác định được dòng tổng "
        f"(các mã dòng: {item_codes}). Hãy kiểm tra lại khoản mục trước khi tính."
    )


def calculate_and_save_report_metrics(
    db: Session,
    report: FinancialReport,
) -> MetricRun:
    """Tính và lưu các chỉ số cho một báo cáo hợp nhất đã rà soát."""

    if report.statement_scope != "CONSOLIDATED":
        raise ValueError("Only consolidated reports are supported.")

    if report.period_end is None:
        raise ValueError("The report must have a period_end.")

    try:
        items = db.scalars(
            select(StatementItem).where(
                StatementItem.report_id == report.id,
                StatementItem.review_status == "APPROVED",
                or_(
                    StatementItem.normalized_code.is_not(None),
                    and_(StatementItem.statement_type == "INCOME_STATEMENT", StatementItem.item_code == "60"),
                ),
            )
        ).all()

        # Gom theo kỳ; nếu bảng lặp cùng nhãn ở dòng tổng và dòng chi tiết,
        # ưu tiên dòng tổng theo mã kế toán (ví dụ 140 thay cho 141).
        items_by_period: dict[date, dict[str, StatementItem]] = {}

        for item in items:
            period_items = items_by_period.setdefault(item.period_end, {})
            code = resolve_approved_item_code(item.normalized_code, item.raw_label, item.statement_type, item.item_code)
            if code is None:
                continue
            existing = period_items.get(code)
            period_items[code] = _select_metric_item(
                code, [existing, item] if existing is not None else [item]
            )

        target_period = report.period_end
        current_items = items_by_period.get(target_period, {})

        # Tìm kỳ so sánh gần nhất có đủ tài sản và vốn chủ sở hữu đã duyệt.
        opening_period = None

        prior_periods = sorted(
            (
                period
                for period in items_by_period
                if period < target_period
            ),
            reverse=True,
        )

        for period in prior_periods:
            period_items = items_by_period[period]
            assets = _item_value(period_items.get("TOTAL_ASSETS"))
            equity = _item_value(period_items.get("TOTAL_EQUITY"))

            if assets is not None and equity is not None:
                opening_period = period
                break

        opening_items = (
            items_by_period.get(opening_period, {})
            if opening_period is not None
            else {}
        )

        # Báo cáo có thể dùng ngày đầu kỳ (01/01) cho số dư đầu kỳ, trong khi
        # doanh thu/lợi nhuận so sánh nằm ở kỳ kết thúc năm trước. Chọn kỳ trước
        # gần nhất có dữ liệu dòng tiền/kết quả kinh doanh cho các phép tăng trưởng.
        previous_period = next(
            (
                period
                for period in prior_periods
                if any(
                    _item_value(items_by_period[period].get(code)) is not None
                    for code in ("NET_REVENUE", "CONSOLIDATED_NET_INCOME")
                )
            ),
            None,
        )
        previous_items = (
            items_by_period.get(previous_period, {})
            if previous_period is not None
            else {}
        )
        current_values = {
            code: _item_value(current_items.get(code))
            for _, code, _ in (
                spec
                for metric_specs in METRIC_INPUT_SPECS.values()
                for spec in metric_specs
            )
        }

        current_values["INVENTORY"] = _item_value(current_items.get("INVENTORY"))
        opening_values = {
            "NET_REVENUE": _item_value(previous_items.get("NET_REVENUE")),
            "CONSOLIDATED_NET_INCOME": _item_value(previous_items.get("CONSOLIDATED_NET_INCOME")),
            "TOTAL_ASSETS": _item_value(
                opening_items.get("TOTAL_ASSETS")
            ),
            "TOTAL_EQUITY": _item_value(
                opening_items.get("TOTAL_EQUITY")
            ),
        }

        calculations = calculate_financial_metrics(
            current_values=current_values,
            opening_values=opening_values,
        )

        run = MetricRun(
            company_profile_id=report.company_profile_id,
            report_id=report.id,
            period_start=report.period_start,
            period_end=report.period_end,
            formula_set_version=FORMULA_SET_VERSION,
            status="RUNNING",
        )
        db.add(run)
        db.flush()

        for metric_code, calculation in calculations.items():
            specs = METRIC_INPUT_SPECS[metric_code]
            if metric_code == "QUICK_RATIO" and current_values["INVENTORY"] is not None:
                specs = (
                    ("current_assets", "CURRENT_ASSETS", "CURRENT"),
                    ("inventory", "INVENTORY", "CURRENT"),
                    ("current_liabilities", "CURRENT_LIABILITIES", "CURRENT"),
                )
            source_items: list[tuple[str, StatementItem]] = []

            for input_role, code, period_kind in specs:
                source_period = (
                    target_period
                    if period_kind == "CURRENT"
                    else opening_period
                )

                if period_kind == "PREVIOUS":
                    source_period = previous_period
                if source_period is None:
                    continue

                source_item = items_by_period.get(
                    source_period, {}
                ).get(code)

                if source_item is not None:
                    source_items.append((input_role, source_item))

            # Từ chối phép tính nếu các khoản tiền không cùng đơn vị.
            units = {
                item.unit.strip().casefold()
                for _, item in source_items
                if _item_value(item) is not None
            }

            if len(units) > 1:
                calculation = MetricCalculation(None, "ERROR")
                explanation = (
                    "Input items use inconsistent units; "
                    "normalize them before calculation."
                )
            elif calculation.result_status == "CALCULATED":
                explanation = (
                    "Calculated from approved, normalized "
                    "statement items."
                )
            elif calculation.result_status == "NOT_APPLICABLE":
                explanation = (
                    "The denominator is zero, so this ratio "
                    "is undefined."
                )
            else:
                explanation = (
                    "One or more required approved inputs are missing."
                )

            unit = METRIC_UNITS[metric_code]
            if unit == "currency":
                unit = source_items[0][1].unit if source_items else report.currency
            result = MetricResult(
                metric_run_id=run.id,
                metric_code=metric_code,
                period_end=target_period,
                value=calculation.value,
                unit=unit,
                result_status=calculation.result_status,
                formula_version=FORMULA_SET_VERSION,
                explanation=explanation,
            )
            db.add(result)
            db.flush()

            for display_order, (input_role, item) in enumerate(
                source_items,
                start=1,
            ):
                db.add(
                    MetricInput(
                        metric_result_id=result.id,
                        statement_item_id=item.id,
                        input_role=input_role,
                        display_order=display_order,
                    )
                )

        run.status = "COMPLETED"
        run.finished_at = datetime.now(timezone.utc)

        db.commit()
        db.refresh(run)
        return run

    except Exception:
        db.rollback()
        raise
