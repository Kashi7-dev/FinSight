from datetime import datetime, timezone, date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.financial_report import FinancialReport
from app.models.metric_input import MetricInput
from app.models.metric_result import MetricResult
from app.models.metric_run import MetricRun
from app.models.statement_item import StatementItem
from app.services.metric_calculation_service import (
    METRIC_UNITS,
    MetricCalculation,
    calculate_financial_metrics,
)


FORMULA_SET_VERSION = "financial-ratios-v1"

# Mỗi bộ ba gồm: vai trò đầu vào, mã khoản mục, kỳ lấy dữ liệu.
# CURRENT là kỳ kết thúc của báo cáo; OPENING là kỳ so sánh trước đó.
METRIC_INPUT_SPECS = {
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


def calculate_and_save_report_metrics(
    db: Session,
    report: FinancialReport,
) -> MetricRun:
    """Tính và lưu 8 chỉ số cho một báo cáo hợp nhất đã rà soát."""

    if report.statement_scope != "CONSOLIDATED":
        raise ValueError("Only consolidated reports are supported.")

    if report.period_end is None:
        raise ValueError("The report must have a period_end.")

    try:
        items = db.scalars(
            select(StatementItem).where(
                StatementItem.report_id == report.id,
                StatementItem.review_status == "APPROVED",
                StatementItem.normalized_code.is_not(None),
            )
        ).all()

        # Gom khoản mục theo ngày kết thúc kỳ và mã chuẩn.
        items_by_period: dict[date, dict[str, StatementItem]] = {}

        for item in items:
            period_items = items_by_period.setdefault(item.period_end, {})
            code = item.normalized_code

            if code in period_items:
                raise ValueError(
                    "Duplicate approved items for "
                    f"{code} on {item.period_end}."
                )

            period_items[code] = item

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

        current_values = {
            code: _item_value(current_items.get(code))
            for _, code, _ in (
                spec
                for metric_specs in METRIC_INPUT_SPECS.values()
                for spec in metric_specs
            )
        }

        opening_values = {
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
            period_start=report.period_start,
            period_end=report.period_end,
            formula_set_version=FORMULA_SET_VERSION,
            status="RUNNING",
        )
        db.add(run)
        db.flush()

        for metric_code, calculation in calculations.items():
            specs = METRIC_INPUT_SPECS[metric_code]
            source_items: list[tuple[str, StatementItem]] = []

            for input_role, code, period_kind in specs:
                source_period = (
                    target_period
                    if period_kind == "CURRENT"
                    else opening_period
                )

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

            result = MetricResult(
                metric_run_id=run.id,
                metric_code=metric_code,
                period_end=target_period,
                value=calculation.value,
                unit=METRIC_UNITS[metric_code],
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