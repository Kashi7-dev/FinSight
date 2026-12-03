from datetime import date
from pathlib import Path

from app.services import hnx_data_source_adapter as adapter
from app.services.hnx_adapter import HnxDisclosure, HnxPdfAttachment


def test_fetch_reports_builds_fetched_financial_report(
    monkeypatch,
    tmp_path,
):
    disclosure = HnxDisclosure(
        published_at="29/04/2026 13:45",
        title="Báo cáo tài chính hợp nhất quý 1",
        article_id=611969,
        file_attach=1,
    )
    attachments = [
        HnxPdfAttachment(
            filename="MIE_ENG_Consolidated_Financial_Statements.pdf",
            url="https://owa.hnx.vn/report-eng.pdf",
        ),
        HnxPdfAttachment(
            filename="MIE_VIE_BCTC_Hop_nhat_quy_1.pdf",
            url="https://owa.hnx.vn/report-vie.pdf",
        ),
    ]
    captured = {"disclosure_queries": []}

    def fake_fetch_company_disclosures(**kwargs):
        captured["disclosure_queries"].append(kwargs)
        if kwargs["from_date"] == "01/04/2026":
            return [disclosure]
        return []

    def fake_fetch_disclosure_attachments(article_id, file_attach):
        captured["attachment_query"] = (article_id, file_attach)
        return attachments

    def fake_download_pdf(url, destination):
        captured["download_url"] = url
        path = Path(destination)
        path.write_bytes(b"%PDF-1.7 fake PDF content")
        return path

    class FakeTemporaryDirectory:
        def __enter__(self):
            return str(tmp_path)

        def __exit__(self, exc_type, exc_value, traceback):
            (tmp_path / "report.pdf").unlink(missing_ok=True)

    monkeypatch.setattr(
        adapter,
        "fetch_company_disclosures",
        fake_fetch_company_disclosures,
    )
    monkeypatch.setattr(
        adapter,
        "fetch_disclosure_attachments",
        fake_fetch_disclosure_attachments,
    )
    monkeypatch.setattr(adapter, "download_pdf", fake_download_pdf)
    monkeypatch.setattr(
        adapter.tempfile,
        "TemporaryDirectory",
        lambda **kwargs: FakeTemporaryDirectory(),
    )

    hnx_adapter = adapter.HnxFinancialDataSourceAdapter(
        source_code="HNX",
        market_code="UC",
    )
    reports = hnx_adapter.fetch_reports(
        ticker_symbol="MIE",
        fiscal_year=2026,
    )

    assert len(reports) == 1

    report = reports[0]
    assert report.source_code == "HNX"
    assert report.ticker_symbol == "MIE"
    assert report.report_type == "QUARTERLY"
    assert report.statement_scope == "CONSOLIDATED"
    assert report.fiscal_year == 2026
    assert report.fiscal_quarter == 1
    assert report.period_end.isoformat() == "2026-03-31"
    assert report.currency == "VND"
    assert report.source_url == "https://owa.hnx.vn/report-vie.pdf"
    assert report.content == b"%PDF-1.7 fake PDF content"

    queries = captured["disclosure_queries"]
    assert len(queries) == 4
    assert queries[0]["market_code"] == "UC"
    assert queries[0]["ticker"] == "MIE"
    assert queries[0]["from_date"] == "01/04/2026"
    assert queries[0]["to_date"] == "30/06/2026"
    assert queries[1]["from_date"] == "01/07/2026"
    assert queries[1]["to_date"] == "30/09/2026"
    assert queries[2]["from_date"] == "01/10/2026"
    assert queries[2]["to_date"] == "31/12/2026"
    assert queries[3]["from_date"] == "01/01/2027"
    assert queries[3]["to_date"] == "30/04/2027"
    assert captured["attachment_query"] == (611969, 1)
    assert captured["download_url"] == "https://owa.hnx.vn/report-vie.pdf"


def test_fetch_reports_skips_title_without_recognized_period(
    monkeypatch,
):
    monkeypatch.setattr(
        adapter,
        "fetch_company_disclosures",
        lambda **kwargs: [
            HnxDisclosure(
                published_at="29/04/2026 13:45",
                title="Thông báo về cổ phiếu MIE",
                article_id=611970,
                file_attach=1,
            )
        ],
    )

    def unexpected_attachments(*args, **kwargs):
        raise AssertionError(
            "Không nên tìm tệp đính kèm khi tiêu đề không có kỳ báo cáo."
        )

    monkeypatch.setattr(
        adapter,
        "fetch_disclosure_attachments",
        unexpected_attachments,
    )

    hnx_adapter = adapter.HnxFinancialDataSourceAdapter(
        source_code="HNX",
        market_code="UC",
    )
    reports = hnx_adapter.fetch_reports(
        ticker_symbol="MIE",
        fiscal_year=2026,
    )

    assert reports == []
def test_infer_period_handles_roman_quarter_and_audited_annual_report():
    assert adapter.HnxFinancialDataSourceAdapter._infer_period(
        "Báo cáo tài chính hợp nhất quý IV",
        2025,
    ) == {
        "report_type": "QUARTERLY",
        "fiscal_quarter": 4,
        "period_end": date(2025, 12, 31),
    }

    assert adapter.HnxFinancialDataSourceAdapter._infer_period(
        "Consolidated audited financial statements",
        2025,
    ) == {
        "report_type": "ANNUAL",
        "fiscal_quarter": None,
        "period_end": date(2025, 12, 31),
    }

def test_disclosure_timeout_error_identifies_publication_window(monkeypatch):
    def timeout(**kwargs):
        raise TimeoutError("HNX did not respond")

    monkeypatch.setattr(adapter, "fetch_company_disclosures", timeout)
    hnx_adapter = adapter.HnxFinancialDataSourceAdapter(
        source_code="HNX", market_code="UC",
    )

    import pytest
    with pytest.raises(
        RuntimeError,
        match=r"MIE, publication window 01/04/2026 to 30/06/2026, page 1.*HNX did not respond",
    ):
        hnx_adapter._fetch_all_disclosures("MIE", 2026)
