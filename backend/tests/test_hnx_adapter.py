from app.services.hnx_adapter import extract_pdf_attachments
from app.services.hnx_adapter import (
    extract_pdf_attachments,
    select_vietnamese_consolidated_report,
)

ARTICLE_URL = (
    "https://hnx.vn/vi-vn/m-upcom/tin-tuc/"
    "Bao%20cao%20tai%20chinh%20hop%20nhat%20quy%201-611969-1.html"
)
from io import BytesIO
from email.message import Message

import pytest
from app.services.hnx_adapter import fetch_article_html
from app.services.hnx_adapter import download_pdf
from pathlib import Path

from app.services import hnx_adapter
from app.services.hnx_adapter import HnxPdfAttachment
from app.services.hnx_adapter import extract_disclosures
from io import BytesIO
from urllib.parse import parse_qs
from app.services import hnx_adapter
from app.services.hnx_adapter import fetch_company_disclosures

def test_extract_pdf_attachments_from_article():
    html = """
    <div>
        <a href="https://owa.hnx.vn/ftp/report_en.pdf" download="true">
            1. MIE_ENG_Consolidated_Financial_Statements.pdf
        </a>
        <a href="https://owa.hnx.vn/ftp/explanation_vi.pdf" download="true">
            2. MIE_VIE_Giai_trinh.pdf
        </a>
        <a href="https://owa.hnx.vn/ftp/no_294.pdf" download="true">
            3. MIE_ENG_No_294.pdf
        </a>
        <a href="https://owa.hnx.vn/ftp/report_vi.pdf" download="true">
            4. MIE_VIE_BCTC_Hop_nhat_quy_1.pdf
        </a>
        <a href="/page.html">Trang khác</a>
    </div>
    """

    attachments = extract_pdf_attachments(html, ARTICLE_URL)

    assert len(attachments) == 4
    assert all(item.url.lower().endswith(".pdf") for item in attachments)

    vietnamese_report = next(
        item for item in attachments
        if "VIE_BCTC_Hop_nhat" in item.filename
    )
    assert vietnamese_report.url == "https://owa.hnx.vn/ftp/report_vi.pdf"
def test_selects_vietnamese_consolidated_report():
    html = """
    <a href="https://owa.hnx.vn/ftp/report_en.pdf">
        MIE_ENG_Consolidated_Financial_Statements.pdf
    </a>
    <a href="https://owa.hnx.vn/ftp/explanation_vi.pdf">
        MIE_VIE_Giai_trinh.pdf
    </a>
    <a href="https://owa.hnx.vn/ftp/report_vi.pdf">
        MIE_VIE_BCTC_Hop_nhat_quy_1.pdf
    </a>
    """

    attachments = extract_pdf_attachments(html, ARTICLE_URL)
    selected = select_vietnamese_consolidated_report(attachments)

    assert selected is not None
    assert selected.filename.endswith("MIE_VIE_BCTC_Hop_nhat_quy_1.pdf")
    assert selected.url == "https://owa.hnx.vn/ftp/report_vi.pdf"
def _patch_pdf_httpx_transport(monkeypatch, handler):
    import httpx

    monkeypatch.setattr(hnx_adapter.shutil, "which", lambda _name: None)
    transport = httpx.MockTransport(handler)
    original_client = httpx.AsyncClient

    def create_client(**kwargs):
        kwargs["transport"] = transport
        return original_client(**kwargs)

    monkeypatch.setattr(hnx_adapter.httpx, "AsyncClient", create_client)


def test_download_pdf_saves_valid_pdf(tmp_path, monkeypatch):
    import httpx

    body = b"%PDF-1.7\nsample PDF content"
    _patch_pdf_httpx_transport(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            headers={"Content-Type": "application/pdf"},
            content=body,
            request=request,
        ),
    )

    destination = tmp_path / "report.pdf"
    result = download_pdf("https://owa.hnx.vn/ftp/report.pdf", destination)

    assert result == destination
    assert destination.read_bytes() == body
    assert not destination.with_suffix(".pdf.part").exists()


def test_download_pdf_rejects_non_pdf_response(tmp_path, monkeypatch):
    import httpx

    _patch_pdf_httpx_transport(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            content=b"<html>not a PDF</html>",
            request=request,
        ),
    )

    destination = tmp_path / "report.pdf"
    with pytest.raises(ValueError, match="không trả về PDF"):
        download_pdf("https://owa.hnx.vn/ftp/not-a-pdf", destination)

    assert not destination.exists()
    assert not destination.with_suffix(".pdf.part").exists()


def test_download_pdf_retries_timeout_while_reading_response(tmp_path, monkeypatch):
    import httpx

    calls = {"count": 0}

    class TimeoutBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise httpx.ReadTimeout("transfer stalled")
            yield b""  # Make this an async generator.

        async def aclose(self):
            return None

    body = b"%PDF-1.7\ncomplete report"

    def handler(request):
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(
                200,
                headers={"Content-Type": "application/pdf"},
                stream=TimeoutBody(),
                request=request,
            )
        return httpx.Response(
            200,
            headers={"Content-Type": "application/pdf"},
            content=body,
            request=request,
        )

    _patch_pdf_httpx_transport(monkeypatch, handler)
    monkeypatch.setattr(hnx_adapter.time, "sleep", lambda _seconds: None)

    destination = tmp_path / "report.pdf"
    result = download_pdf("https://owa.hnx.vn/ftp/report.pdf", destination)

    assert calls["count"] == 2
    assert result.read_bytes() == body
    assert not destination.with_suffix(".pdf.part").exists()


def test_download_pdf_retries_when_content_length_shows_truncation(
    tmp_path, monkeypatch,
):
    import httpx

    calls = {"count": 0}
    body = b"%PDF-1.7\ncomplete report"

    def handler(request):
        calls["count"] += 1
        response_body = b"%PDF-1.7\nshort" if calls["count"] == 1 else body
        expected = len(response_body) + 50 if calls["count"] == 1 else len(body)
        return httpx.Response(
            200,
            headers={
                "Content-Type": "application/pdf",
                "Content-Length": str(expected),
            },
            content=response_body,
            request=request,
        )

    _patch_pdf_httpx_transport(monkeypatch, handler)
    monkeypatch.setattr(hnx_adapter.time, "sleep", lambda _seconds: None)

    destination = tmp_path / "report.pdf"
    result = download_pdf("https://owa.hnx.vn/ftp/report.pdf", destination)

    assert calls["count"] == 2
    assert result.read_bytes() == body
    assert not destination.with_suffix(".pdf.part").exists()

def test_fetch_article_html_returns_html(monkeypatch):
    response = BytesIO(b"<html><body>HNX article</body></html>")
    response.headers = Message()
    response.headers["Content-Type"] = "text/html; charset=utf-8"

    monkeypatch.setattr(
        "app.services.hnx_adapter.urlopen",
        lambda request, timeout: response,
    )

    html = fetch_article_html("https://hnx.vn/article.html")

    assert "<body>HNX article</body>" in html


def test_fetch_article_html_rejects_non_html_response(monkeypatch):
    response = BytesIO(b"%PDF-1.7")
    response.headers = Message()
    response.headers["Content-Type"] = "application/pdf"

    monkeypatch.setattr(
        "app.services.hnx_adapter.urlopen",
        lambda request, timeout: response,
    )

    with pytest.raises(ValueError, match="không trả về HTML"):
        fetch_article_html("https://hnx.vn/not-html")
def test_fetch_and_inspect_article_report_runs_pipeline(monkeypatch):
    article_url = "https://hnx.vn/article.html"
    destination = Path("storage/test_report.pdf")
    attachment = HnxPdfAttachment(
        filename="MIE_VIE_BCTC_Hop_nhat.pdf",
        url="https://owa.hnx.vn/ftp/report.pdf",
    )
    fake_quality = object()
    calls = []

    def fake_fetch(url):
        calls.append(("fetch", url))
        return "<html>article</html>"

    def fake_extract(html, url):
        calls.append(("extract", html, url))
        return [attachment]

    def fake_select(attachments):
        calls.append(("select", attachments))
        return attachment

    def fake_download(url, path):
        calls.append(("download", url, path))
        return destination

    def fake_inspect(path, *, company_markers, period_markers):
        calls.append(("inspect", path, company_markers, period_markers))
        return fake_quality

    monkeypatch.setattr(hnx_adapter, "fetch_article_html", fake_fetch)
    monkeypatch.setattr(hnx_adapter, "extract_pdf_attachments", fake_extract)
    monkeypatch.setattr(
        hnx_adapter, "select_vietnamese_consolidated_report", fake_select
    )
    monkeypatch.setattr(hnx_adapter, "download_pdf", fake_download)
    monkeypatch.setattr(hnx_adapter, "inspect_financial_pdf", fake_inspect)

    result_attachment, result_path, result_quality = (
        hnx_adapter.fetch_and_inspect_article_report(
            article_url,
            destination,
            company_markers=("MIE",),
            period_markers=("Quý 1 năm 2026",),
        )
    )

    assert result_attachment == attachment
    assert result_path == destination
    assert result_quality is fake_quality
    assert [call[0] for call in calls] == [
        "fetch",
        "extract",
        "select",
        "download",
        "inspect",
    ]


def test_pipeline_stops_when_no_report_is_selected(monkeypatch):
    monkeypatch.setattr(
        hnx_adapter,
        "fetch_article_html",
        lambda url: "<html>article</html>",
    )
    monkeypatch.setattr(
        hnx_adapter,
        "extract_pdf_attachments",
        lambda html, url: [],
    )
    monkeypatch.setattr(
        hnx_adapter,
        "select_vietnamese_consolidated_report",
        lambda attachments: None,
    )

    def unexpected_call(*args, **kwargs):
        raise AssertionError("Không nên tải hay kiểm tra PDF khi chưa chọn được báo cáo")

    monkeypatch.setattr(hnx_adapter, "download_pdf", unexpected_call)
    monkeypatch.setattr(hnx_adapter, "inspect_financial_pdf", unexpected_call)

    with pytest.raises(ValueError, match="Không tìm thấy PDF"):
        hnx_adapter.fetch_and_inspect_article_report(
            "https://hnx.vn/article.html",
            "storage/test_report.pdf",
            company_markers=("MIE",),
            period_markers=("Quý 1 năm 2026",),
        )
    
def test_extracts_hnx_disclosure_article_id_and_title():
    html = """
    <table>
      <tbody>
        <tr>
          <td>1</td>
          <td>29/04/2026 13:45</td>
          <td>
            <a href="javascript:;"
               onclick="return XemChiTietDetailArticlesByID(611969,1)">
              Báo cáo tài chính hợp nhất quý 1
            </a>
          </td>
        </tr>
      </tbody>
    </table>
    """

    items = extract_disclosures(html)

    assert len(items) == 1
    assert items[0].article_id == 611969
    assert items[0].file_attach == 1
    assert items[0].published_at == "29/04/2026 13:45"
    assert items[0].title == "Báo cáo tài chính hợp nhất quý 1"
def test_fetch_company_disclosures_posts_filters_and_parses_response(
    monkeypatch,
):
    html = """
    <table>
      <tr>
        <td>1</td>
        <td>29/04/2026 13:45</td>
        <td>
          <a onclick="return XemChiTietDetailArticlesByID(611969,1)">
            Báo cáo tài chính hợp nhất quý 1
          </a>
        </td>
      </tr>
    </table>
    """
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["form"] = parse_qs(request.data.decode("utf-8"))
        return BytesIO(html.encode("utf-8"))

    monkeypatch.setattr(
        "app.services.hnx_adapter.urlopen",
        fake_urlopen,
    )

    results = fetch_company_disclosures(
        ticker="MIE",
        market_code="UC",
        from_date="28/04/2026",
        to_date="30/04/2026",
    )

    assert captured["url"].endswith("/ModuleIssuer/List/ThongTinCongBo")
    assert captured["method"] == "POST"
    assert captured["form"]["pStockCode"] == ["MIE"]
    assert captured["form"]["pMarketCode"] == ["UC"]
    assert captured["form"]["pNhomTin"] == ["'FIN_REPORT'"]
    assert captured["form"]["pFromDate"] == ["28/04/2026"]
    assert captured["form"]["pToDate"] == ["30/04/2026"]

    assert len(results) == 1
    assert results[0].article_id == 611969
    assert results[0].title == "Báo cáo tài chính hợp nhất quý 1"
    
def test_fetch_disclosure_attachments_sends_article_and_file_attach(
    monkeypatch,
):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["form"] = parse_qs(request.data.decode("utf-8"))
        captured["timeout"] = timeout

        return BytesIO(
            b'<a href="https://owa.hnx.vn/report.pdf">report.pdf</a>'
        )

    monkeypatch.setattr(hnx_adapter, "urlopen", fake_urlopen)

    attachments = hnx_adapter.fetch_disclosure_attachments(
        article_id=611969,
        file_attach=1,
    )

    assert captured["method"] == "POST"
    assert captured["form"]["pArticlesID"] == ["611969"]
    assert captured["form"]["pFileAttach"] == ["1"]
    assert len(attachments) == 1
    assert attachments[0].filename == "report.pdf"

def test_fetch_company_disclosures_retries_temporary_timeout(monkeypatch):
    html = """<table><tr><td>1</td><td>29/04/2026 13:45</td><td>
      <a onclick="return XemChiTietDetailArticlesByID(611969,1)">
      Báo cáo tài chính hợp nhất quý 1</a></td></tr></table>"""
    calls = {"count": 0}

    def flaky_urlopen(request, timeout):
        calls["count"] += 1
        if calls["count"] == 1:
            raise TimeoutError("temporary HNX timeout")
        return BytesIO(html.encode("utf-8"))

    monkeypatch.setattr(hnx_adapter, "urlopen", flaky_urlopen)
    monkeypatch.setattr(hnx_adapter.time, "sleep", lambda _seconds: None)

    results = fetch_company_disclosures(
        ticker="MIE", market_code="UC",
        from_date="28/04/2026", to_date="30/04/2026",
    )

    assert calls["count"] == 2
    assert [item.article_id for item in results] == [611969]


def test_fetch_company_disclosures_stops_after_bounded_timeout_retries(monkeypatch):
    calls = {"count": 0}

    def timeout_urlopen(request, timeout):
        calls["count"] += 1
        raise TimeoutError("HNX did not respond")

    monkeypatch.setattr(hnx_adapter, "urlopen", timeout_urlopen)
    monkeypatch.setattr(hnx_adapter.time, "sleep", lambda _seconds: None)

    with pytest.raises(TimeoutError, match="HNX did not respond"):
        fetch_company_disclosures(
            ticker="MIE", market_code="UC",
            from_date="28/04/2026", to_date="30/04/2026",
        )

    assert calls["count"] == hnx_adapter.HNX_REQUEST_ATTEMPTS


def test_download_pdf_resumes_curl_partial_transfer(tmp_path, monkeypatch):
    import subprocess

    body = b"%PDF-1.7\ncomplete report"
    calls = {"count": 0}

    monkeypatch.setattr(hnx_adapter.shutil, "which", lambda _name: "curl.exe")

    def fake_run(command, **kwargs):
        calls["count"] += 1
        output_path = Path(command[command.index("--output") + 1])
        headers_path = Path(command[command.index("--dump-header") + 1])
        offset = output_path.stat().st_size if output_path.exists() else 0
        if calls["count"] == 1:
            output_path.write_bytes(body[:10])
            headers_path.write_text(
                "HTTP/1.1 200 OK\r\nContent-Type: application/pdf\r\n"
                f"Content-Length: {len(body)}\r\n\r\n",
                encoding="iso-8859-1",
            )
            return subprocess.CompletedProcess(
                command, 28, stdout=f"200\napplication/pdf\n10\n", stderr="timed out"
            )

        assert offset == 10
        with output_path.open("ab") as output_file:
            output_file.write(body[offset:])
        headers_path.write_text(
            "HTTP/1.1 206 Partial Content\r\nContent-Type: application/pdf\r\n"
            f"Content-Range: bytes {offset}-{len(body)-1}/{len(body)}\r\n"
            f"Content-Length: {len(body)-offset}\r\n\r\n",
            encoding="iso-8859-1",
        )
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=f"206\napplication/pdf\n{len(body)-offset}\n",
            stderr="",
        )

    monkeypatch.setattr(hnx_adapter.subprocess, "run", fake_run)
    destination = tmp_path / "report.pdf"

    result = download_pdf("https://owa.hnx.vn/ftp/report.pdf", destination)

    assert calls["count"] == 2
    assert result.read_bytes() == body
    assert not destination.with_suffix(".pdf.part").exists()
