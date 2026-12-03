"""Import Vnstock Fundamental data using the shared report review workflow."""

import re
from calendar import monthrange
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.background_task import BackgroundTask
from app.models.company_profile import CompanyProfile
from app.models.data_source import DataSource
from app.models.financial_report import FinancialReport
from app.models.statement_item import StatementItem
from app.models.sync_run import SyncRun
from app.services.local_statement_extraction import ROWS
from app.services.statement_item_normalizer import _normalize_label, normalize_financial_item_code

TICKER_PATTERN = r"^[A-Z0-9]{2,6}$"

METHODS = {
    "balance_sheet": "BALANCE_SHEET",
    "income_statement": "INCOME_STATEMENT",
    "cash_flow": "CASH_FLOW",
}
PERIOD = re.compile(r"(\d{4})(?:-Q([1-4]))?")
SOURCE = "fhsc"


class VnstockConfigurationError(RuntimeError):
    """Operator action is required before retrying the import."""


MISSING_FHSC_KEY = "Không nhập được Vnstock/FHSC: thiếu FHSC_API_KEY trên worker."


def _financial_client(ticker: str):
    try:
        from vnstock import Fundamental
    except ImportError as exc:
        raise VnstockConfigurationError("Thiếu Vnstock 6. Cài backend/requirements-vnstock.txt trong môi trường worker.") from exc
    return Fundamental().equity(ticker)


def _period_rows(table, statement_type: str, year: int) -> dict:
    if table.empty:
        return {}
    required_columns = {"period", "id", "name", "unit", "value", "line_code"}
    if not required_columns.issubset(table.columns):
        raise ValueError("Vnstock trả dữ liệu khác cấu trúc bảng dọc v5.")
    periods = {}
    for row in table.to_dict(orient="records"):
        period = PERIOD.fullmatch(str(row["period"]))
        if not period or int(period[1]) != year:
            continue
        if _normalize_label(str(row["unit"])) not in {"vnd", "dong"}:
            continue
        name = str(row["name"]).strip()
        provider_id = str(row["id"]).strip()
        code = str(row["line_code"]).strip()
        if not name or not provider_id or len(provider_id) > 100 or row["name"] is None or row["id"] is None:
            continue
        name_normalized = _normalize_label(name)
        normalized_code = normalize_financial_item_code(name)
        standard = ROWS[statement_type].get(code)
        if standard and any(name_normalized.startswith(label) for label in standard[1]):
            normalized_code = standard[0]
        if statement_type == "INCOME_STATEMENT" and provider_id == "IS_NET_REVENUE":
            normalized_code = "NET_REVENUE"
        try:
            value = Decimal(str(row["value"]))
        except InvalidOperation:
            continue
        if not value.is_finite() or abs(value) >= Decimal("1e18"):
            continue
        slot = int(period[2]) if period[2] else None
        fields = {
            "statement_type": statement_type,
            "item_code": code if code.isdigit() else provider_id,
            "raw_label": name,
            "normalized_code": normalized_code,
            "raw_value_text": str(value),
            "value": value,
            "unit": "VND",
            "value_status": "PRESENT",
            "review_status": "PENDING_REVIEW",
        }
        key = (statement_type, fields["item_code"], normalized_code or name_normalized)
        bucket = periods.setdefault(slot, {})
        if key in bucket and bucket[key] != fields:
            raise ValueError(f"Vnstock trả hai giá trị khác nhau cho cùng mã {provider_id}.")
        bucket[key] = fields
    return periods


def _report_dates(year: int, quarter: int | None) -> tuple[date | None, date]:
    end_month = quarter * 3 if quarter else 12
    # The provider period identifies the quarter but does not confirm its start.
    start = None if quarter else date(year, 1, 1)
    return start, date(year, end_month, monthrange(year, end_month)[1])


def _save_period(db: Session, company_id, source_id, year: int, quarter: int | None, items: dict) -> bool:
    start, end = _report_dates(year, quarter)
    report = db.scalar(select(FinancialReport).where(
        FinancialReport.company_profile_id == company_id,
        FinancialReport.data_source_id == source_id,
        FinancialReport.period_end == end,
        FinancialReport.report_type == ("QUARTERLY" if quarter else "ANNUAL"),
    ))
    if report is None:
        report = FinancialReport(
            company_profile_id=company_id, data_source_id=source_id, origin="EXTERNAL",
            report_type="QUARTERLY" if quarter else "ANNUAL", statement_scope="CONSOLIDATED",
            fiscal_year=year, fiscal_quarter=quarter, period_start=start, period_end=end,
            currency="VND", original_filename="Vnstock / FHSC", status="REVIEW_REQUIRED",
        )
        db.add(report)
        db.flush()
    existing = {
        (item.statement_type, item.item_code, item.normalized_code or _normalize_label(item.raw_label))
        for item in db.scalars(select(StatementItem).where(StatementItem.report_id == report.id))
    }
    added = [fields for key, fields in items.items() if key not in existing]
    if not added:
        return False
    db.add_all(StatementItem(report_id=report.id, period_end=end, **fields) for fields in added)
    report.status = "REVIEW_REQUIRED"
    return True


def _lookup_company_name(ticker: str) -> str:
    from vnstock import Reference

    table = Reference(SOURCE).equity.catalog()
    names = {
        row["name"].strip() for row in table.to_dict(orient="records")
        if str(row.get("symbol", "")).strip().upper() == ticker
        and isinstance(row.get("name"), str) and 0 < len(row["name"].strip()) <= 255
    }
    if len(names) != 1:
        raise RuntimeError(f"Vnstock: không tìm được tên doanh nghiệp xác thực cho mã {ticker}.")
    return names.pop()


def find_shared_company(db: Session, ticker: str) -> CompanyProfile | None:
    return db.scalar(select(CompanyProfile).where(
        CompanyProfile.scope == "SHARED",
        func.upper(func.trim(CompanyProfile.ticker_symbol)) == ticker,
    ).order_by(CompanyProfile.created_at, CompanyProfile.id).limit(1))


def sync_vnstock_reports(
    db: Session, company: CompanyProfile | None, source: DataSource, fiscal_year: int,
    *, ticker_symbol: str | None = None, task_id: UUID | None = None,
) -> None:
    company_id, source_id = company.id if company else None, source.id
    ticker = ((company.ticker_symbol if company else ticker_symbol) or "").strip().upper()
    run = SyncRun(data_source_id=source_id, status="RUNNING")
    db.add(run)
    db.commit()
    run_id = run.id
    problems = []
    periods = {}
    try:
        if not re.fullmatch(TICKER_PATTERN, ticker):
            raise ValueError("Mã cổ phiếu không hợp lệ với Vnstock.")
        client = _financial_client(ticker)
        for method, statement_type in METHODS.items():
            try:
                table = getattr(client, method)(
                    period=None, lang="vi", format="long", compat="v5", source=SOURCE,
                )
                parsed = _period_rows(table, statement_type, fiscal_year)
                if not parsed:
                    problems.append(f"{method}: không có dữ liệu VND cho năm {fiscal_year}")
                for quarter, items in parsed.items():
                    periods.setdefault(quarter, {}).update(items)
            except (Exception, SystemExit) as exc:
                if getattr(exc, "code", None) == "VNSTOCK_CREDENTIAL_MISSING":
                    raise VnstockConfigurationError(MISSING_FHSC_KEY) from None
                error = type(exc).__name__
                if isinstance(exc, ValueError):
                    error = str(exc) if str(exc).startswith("Vnstock trả") else error
                problems.append(f"{method}: {error}")
        if not periods:
            raise RuntimeError("Không nhập được Vnstock/FHSC. Kiểm tra FHSC_API_KEY và kỳ dữ liệu. " + "; ".join(problems))
        if company_id is None:
            existing = find_shared_company(db, ticker)
            company_name = None if existing else _lookup_company_name(ticker)
            # Serialize profile creation across workers, and recheck after locking.
            db.scalar(select(DataSource.id).where(DataSource.id == source_id).with_for_update())
            existing = find_shared_company(db, ticker)
            if existing is None:
                if company_name is None:
                    raise RuntimeError("Vnstock: hồ sơ chia sẻ vừa bị thay đổi. Hãy thử lại.")
                existing = CompanyProfile(
                    name=company_name, ticker_symbol=ticker, scope="SHARED", country_code="VN",
                )
                db.add(existing)
                db.flush()
            company_id = existing.id
            if task_id:
                task = db.get(BackgroundTask, task_id)
                if task is not None:
                    task.company_profile_id = company_id
        # Serialize imports for this company so concurrent retries cannot duplicate a period.
        db.scalar(select(CompanyProfile.id).where(CompanyProfile.id == company_id).with_for_update())
        run.records_fetched = len(periods)
        run.records_accepted = sum(
            _save_period(db, company_id, source_id, fiscal_year, quarter, items)
            for quarter, items in periods.items()
        )
        run.status = "PARTIAL" if problems else "COMPLETED"
        run.error_message = "; ".join(problems) or None
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
    except (Exception, SystemExit) as exc:
        if getattr(exc, "code", None) == "VNSTOCK_CREDENTIAL_MISSING":
            exc = VnstockConfigurationError(MISSING_FHSC_KEY)
        db.rollback()
        failed = db.get(SyncRun, run_id)
        message = str(exc) if isinstance(exc, RuntimeError) and str(exc).startswith(("Thiếu Vnstock", "Không nhập được Vnstock", "Vnstock:")) else f"Vnstock: {type(exc).__name__}"
        failed.status = "FAILED"
        failed.error_message = message
        failed.finished_at = datetime.now(timezone.utc)
        db.commit()
        if isinstance(exc, VnstockConfigurationError):
            raise exc from None
        raise RuntimeError(message) from None
