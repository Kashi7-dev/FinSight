from calendar import monthrange
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models.data_source import DataSource
from app.models.financial_report import FinancialReport
from app.models.statement_item import StatementItem


from app.schemas.forecast import HistoricalPoint
from app.services.statement_item_normalizer import resolve_approved_item_code


def _choose_points(candidates: list[HistoricalPoint]) -> HistoricalPoint | None:
    report_points = [point for point in candidates if point.source_code != "VNSTOCK"]
    candidates = report_points or candidates
    if len({(point.period_end, point.value, point.unit) for point in candidates}) != 1:
        return None
    return candidates[0]


def approved_observations(
    db: Session, company_id: UUID, frequency: str, code: str,
) -> dict[int, HistoricalPoint]:
    report_scope = (
        FinancialReport.company_profile_id == company_id,
        FinancialReport.report_type == frequency,
        FinancialReport.statement_scope == "CONSOLIDATED",
        FinancialReport.period_end.is_not(None),
    )
    code_filter = StatementItem.normalized_code == code
    if code == "CONSOLIDATED_NET_INCOME":
        code_filter = or_(code_filter, and_(
            StatementItem.normalized_code.is_(None),
            StatementItem.statement_type == "INCOME_STATEMENT",
            StatementItem.item_code == "60",
        ))
    reports = db.execute(
        select(FinancialReport, StatementItem, DataSource.source_code)
        .join(StatementItem, StatementItem.report_id == FinancialReport.id)
        .outerjoin(DataSource, DataSource.id == FinancialReport.data_source_id)
        .where(
            *report_scope, code_filter,
            StatementItem.review_status == "APPROVED",
            StatementItem.value_status == "PRESENT",
            StatementItem.value.is_not(None),
        )
        .order_by(FinancialReport.created_at.desc(), FinancialReport.id, StatementItem.id)
    )
    primary: dict[int, list[HistoricalPoint]] = {}
    comparisons: dict[int, list[HistoricalPoint]] = {}
    comparison_periods = set()
    if frequency == "ANNUAL":
        comparison_periods = {
            (year, period_end) for year, period_end in db.execute(
                select(FinancialReport.fiscal_year, FinancialReport.period_end).where(
                    *report_scope, FinancialReport.status == "COMPLETED",
                )
            )
        }

    for report, item, source_code in reports:
        if resolve_approved_item_code(item.normalized_code, item.raw_label, item.statement_type, item.item_code) != code:
            continue
        if report.period_end is None or item.value is None:
            continue
        comparative = report.period_end != item.period_end
        slot = report.fiscal_year
        if comparative:
            # Use only an immediately following annual report's approved comparison
            # for a period with its own completed consolidated report.
            slot -= 1
            if (
                frequency != "ANNUAL"
                or (slot, item.period_end) not in comparison_periods
                or next_period(item.period_end, frequency) != report.period_end
            ):
                continue
        elif frequency == "QUARTERLY":
            if report.fiscal_quarter is None:
                continue
            slot = slot * 4 + report.fiscal_quarter
        point = HistoricalPoint(
            period_end=item.period_end, value=item.value, unit=item.unit.strip().upper(),
            source_report_id=report.id, source_report_year=report.fiscal_year,
            source_page=item.source_page, source_code=source_code, is_comparative=comparative,
        )
        bucket = comparisons if comparative else primary
        bucket.setdefault(slot, []).append(point)

    observations = {}
    for slot in sorted(primary.keys() | comparisons.keys()):
        # A conflicting primary value cannot be silently substituted.
        candidates = primary[slot] if slot in primary else comparisons[slot]
        agreed = _choose_points(candidates)
        if agreed is not None:
            observations[slot] = agreed
    return observations


def approved_series(
    db: Session, company_id: UUID, frequency: str, code: str,
) -> dict[int, tuple[date, Decimal, str]]:
    return {
        slot: (point.period_end, point.value, point.unit)
        for slot, point in approved_observations(db, company_id, frequency, code).items()
        if point.value is not None and point.unit is not None
    }


def next_period(period: date, frequency: str) -> date:
    year, month = divmod(period.year * 12 + period.month - 1 + (
        12 if frequency == "ANNUAL" else 3
    ), 12)
    month += 1
    last_day = monthrange(year, month)[1]
    if period.day == monthrange(period.year, period.month)[1]:
        return date(year, month, last_day)
    return date(year, month, min(period.day, last_day))


def forecast_drift(values: list[Decimal]) -> Decimal:
    return values[-1] + (values[-1] - values[0]) / (len(values) - 1)
