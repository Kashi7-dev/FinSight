from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol


ReportType = Literal["ANNUAL", "QUARTERLY", "INTERIM"]
StatementScope = Literal["CONSOLIDATED", "SEPARATE"]


@dataclass(frozen=True)
class FetchedFinancialReport:
    source_code: str
    ticker_symbol: str
    report_type: ReportType
    statement_scope: StatementScope
    fiscal_year: int
    fiscal_quarter: int | None
    period_start: date | None
    period_end: date
    currency: str
    original_filename: str
    source_url: str
    content: bytes


class FinancialDataSourceAdapter(Protocol):
    def fetch_reports(
        self,
        *,
        ticker_symbol: str,
        fiscal_year: int,
    ) -> list[FetchedFinancialReport]:
        """Lấy các báo cáo PDF của một công ty trong năm được yêu cầu."""
        ...