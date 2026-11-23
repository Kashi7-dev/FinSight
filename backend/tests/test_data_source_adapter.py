from datetime import date

from app.services.data_source_adapter import (
    FetchedFinancialReport,
    FinancialDataSourceAdapter,
)


class FakeFinancialDataSourceAdapter:
    def __init__(self):
        self.last_request = None

    def fetch_reports(
        self,
        *,
        ticker_symbol: str,
        fiscal_year: int,
    ) -> list[FetchedFinancialReport]:
        self.last_request = (ticker_symbol, fiscal_year)

        return [
            FetchedFinancialReport(
                source_code="TEST_SOURCE",
                ticker_symbol=ticker_symbol,
                report_type="ANNUAL",
                statement_scope="CONSOLIDATED",
                fiscal_year=fiscal_year,
                fiscal_quarter=None,
                period_start=date(fiscal_year, 1, 1),
                period_end=date(fiscal_year, 12, 31),
                currency="VND",
                original_filename="sample-report.pdf",
                source_url="https://example.test/sample-report.pdf",
                content=b"%PDF-1.7 fake test document",
            )
        ]


def test_fake_adapter_implements_data_source_contract():
    adapter: FinancialDataSourceAdapter = (
        FakeFinancialDataSourceAdapter()
    )

    reports = adapter.fetch_reports(
        ticker_symbol="HPG",
        fiscal_year=2024,
    )

    assert adapter.last_request == ("HPG", 2024)
    assert len(reports) == 1
    assert reports[0].source_code == "TEST_SOURCE"
    assert reports[0].ticker_symbol == "HPG"
    assert reports[0].fiscal_year == 2024
    assert reports[0].statement_scope == "CONSOLIDATED"
    assert reports[0].content.startswith(b"%PDF")