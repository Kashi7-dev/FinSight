from calendar import monthrange
from datetime import date, timedelta
from pathlib import Path
import re
import tempfile
import unicodedata

from app.services.data_source_adapter import FetchedFinancialReport
from app.services.hnx_adapter import (
    download_pdf,
    fetch_company_disclosures,
    fetch_disclosure_attachments,
    select_vietnamese_consolidated_report,
)


class HnxFinancialDataSourceAdapter:
    """Adapter lấy báo cáo tài chính hợp nhất tiếng Việt từ HNX."""

    def __init__(
        self,
        *,
        source_code: str = "HNX",
        market_code: str,
    ) -> None:
        self.source_code = source_code
        self.market_code = market_code

    def fetch_reports(
        self,
        *,
        ticker_symbol: str,
        fiscal_year: int,
    ) -> list[FetchedFinancialReport]:
        ticker = ticker_symbol.strip().upper()
        disclosures = self._fetch_all_disclosures(ticker, fiscal_year)
        reports: list[FetchedFinancialReport] = []
        seen_urls: set[str] = set()

        for disclosure in disclosures:
            period = self._infer_period(disclosure.title, fiscal_year)
            if period is None:
                continue

            try:
                attachments = fetch_disclosure_attachments(
                    disclosure.article_id,
                    disclosure.file_attach,
                )
            except Exception as exc:
                raise RuntimeError(
                    "HNX attachment lookup failed for disclosure "
                    f"{disclosure.article_id}: {exc}"
                ) from exc
            attachment = select_vietnamese_consolidated_report(attachments)

            if attachment is None or attachment.url in seen_urls:
                continue

            with tempfile.TemporaryDirectory(prefix="finsight_hnx_") as temp_dir:
                try:
                    pdf_path = download_pdf(
                        attachment.url,
                        Path(temp_dir) / "report.pdf",
                    )
                except Exception as exc:
                    raise RuntimeError(
                        "HNX PDF download failed for disclosure "
                        f"{disclosure.article_id} ({attachment.filename}): {exc}"
                    ) from exc
                content = pdf_path.read_bytes()

            reports.append(
                FetchedFinancialReport(
                    source_code=self.source_code,
                    ticker_symbol=ticker,
                    report_type=period["report_type"],
                    statement_scope="CONSOLIDATED",
                    fiscal_year=fiscal_year,
                    fiscal_quarter=period["fiscal_quarter"],
                    period_start=date(fiscal_year, 1, 1),
                    period_end=period["period_end"],
                    currency="VND",
                    original_filename=attachment.filename,
                    source_url=attachment.url,
                    content=content,
                )
            )
            seen_urls.add(attachment.url)

        return reports

    def _fetch_all_disclosures(self, ticker: str, fiscal_year: int):
        """Search the usual HNX publication windows for each fiscal period."""
        disclosures = []
        seen_ids: set[int] = set()
        windows = (
            (date(fiscal_year, 4, 1), date(fiscal_year, 6, 30)),
            (date(fiscal_year, 7, 1), date(fiscal_year, 9, 30)),
            (date(fiscal_year, 10, 1), date(fiscal_year, 12, 31)),
            (date(fiscal_year + 1, 1, 1), date(fiscal_year + 1, 4, 30)),
        )

        for window_start, window_end in windows:
            for page in range(1, 21):
                from_date = window_start.strftime("%d/%m/%Y")
                to_date = window_end.strftime("%d/%m/%Y")
                try:
                    page_items = fetch_company_disclosures(
                        ticker=ticker,
                        market_code=self.market_code,
                        from_date=from_date,
                        to_date=to_date,
                        page=page,
                        records_per_page=50,
                    )
                except Exception as exc:
                    raise RuntimeError(
                        "HNX disclosure lookup failed for "
                        f"{ticker}, publication window {from_date} to {to_date}, "
                        f"page {page}: {exc}"
                    ) from exc

                for item in page_items:
                    if item.article_id not in seen_ids:
                        disclosures.append(item)
                        seen_ids.add(item.article_id)

                if len(page_items) < 50:
                    break

        return disclosures

    @staticmethod
    def _infer_period(title: str, fiscal_year: int) -> dict | None:
        normalized = unicodedata.normalize("NFD", title.casefold())
        normalized = "".join(
            character
            for character in normalized
            if unicodedata.category(character) != "Mn"
        )

        quarter_match = re.search(
            r"\bquy\s*(iv|iii|ii|i|[1-4])\b|\bq\s*([1-4])\b",
            normalized,
        )
        if quarter_match:
            quarter_token = quarter_match.group(1) or quarter_match.group(2)
            roman_quarters = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
            quarter = (
                int(quarter_token)
                if quarter_token.isdigit()
                else roman_quarters[quarter_token]
            )
            end_month = quarter * 3
            end_day = monthrange(fiscal_year, end_month)[1]

            return {
                "report_type": "QUARTERLY",
                "fiscal_quarter": quarter,
                "period_end": date(fiscal_year, end_month, end_day),
            }

        if re.search(r"\b(nam|annual)\b", normalized) or "kiem toan" in normalized or "audited" in normalized:
            return {
                "report_type": "ANNUAL",
                "fiscal_quarter": None,
                "period_end": date(fiscal_year, 12, 31),
            }

        if "6 thang" in normalized or "ban nien" in normalized:
            return {
                "report_type": "INTERIM",
                "fiscal_quarter": None,
                "period_end": date(fiscal_year, 6, 30),
            }

        return None