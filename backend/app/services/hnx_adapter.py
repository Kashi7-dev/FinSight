from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
import asyncio
import re
import socket
import ssl
import time
import shutil
import subprocess

import httpx
from urllib.error import URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from app.services.pdf_quality_service import inspect_financial_pdf


HNX_REQUEST_ATTEMPTS = 3
HNX_RETRY_DELAY_SECONDS = 1
HNX_DOWNLOAD_ATTEMPTS = 2
HNX_DOWNLOAD_TIMEOUT_SECONDS = 150
HNX_DOWNLOAD_READ_TIMEOUT_SECONDS = 20
HNX_CURL_ATTEMPTS = 6
HNX_CURL_MAX_TIME_SECONDS = 180


def _is_timeout_error(exc: Exception) -> bool:
    return (
        isinstance(exc, (TimeoutError, socket.timeout, httpx.TimeoutException))
        or (
            isinstance(exc, URLError)
            and isinstance(exc.reason, (TimeoutError, socket.timeout))
        )
    )


def _urlopen_with_retry(request: Request, *, timeout: int):
    """Retry temporary connection/read-header timeouts to HNX a bounded number of times."""
    for attempt in range(1, HNX_REQUEST_ATTEMPTS + 1):
        try:
            return urlopen(request, timeout=timeout)
        except Exception as exc:
            if not _is_timeout_error(exc) or attempt == HNX_REQUEST_ATTEMPTS:
                raise
            time.sleep(HNX_RETRY_DELAY_SECONDS * attempt)

    raise RuntimeError("Unreachable retry state")


@dataclass(frozen=True)
class HnxPdfAttachment:
    filename: str
    url: str


class _PdfLinkParser(HTMLParser):
    def __init__(self, article_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.article_url = article_url
        self.attachments: list[HnxPdfAttachment] = []
        self._current_href: str | None = None
        self._current_text: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() != "a":
            return

        attributes = dict(attrs)
        href = attributes.get("href")
        if not href:
            return

        self._current_href = href
        self._current_text = []

    def handle_data(self, data: str) -> None:
        if self._current_href is not None:
            self._current_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() != "a" or self._current_href is None:
            return

        url = urljoin(self.article_url, self._current_href)
        filename = " ".join("".join(self._current_text).split())

        if urlsplit(url).path.casefold().endswith(".pdf"):
            self.attachments.append(
                HnxPdfAttachment(filename=filename, url=url)
            )

        self._current_href = None
        self._current_text = []


def extract_pdf_attachments(
    html: str,
    article_url: str,
) -> list[HnxPdfAttachment]:
    """Lấy các liên kết PDF đính kèm từ HTML bài công bố HNX."""
    parser = _PdfLinkParser(article_url)
    parser.feed(html)
    return parser.attachments


def select_vietnamese_consolidated_report(
    attachments: list[HnxPdfAttachment],
) -> HnxPdfAttachment | None:
    """Chọn PDF báo cáo tài chính hợp nhất tiếng Việt từ danh sách tệp."""

    for attachment in attachments:
        name = attachment.filename.casefold()

        is_vietnamese = "vie" in name or "vietnamese" in name
        is_financial_statement = (
            "bctc" in name or "financial_statement" in name
        )
        is_consolidated = "hop_nhat" in name or "consolidated" in name
        is_explanation = "giai_trinh" in name or "explanation" in name

        if (
            is_vietnamese
            and is_financial_statement
            and is_consolidated
            and not is_explanation
        ):
            return attachment

    return None


async def _download_pdf_once(url: str, temporary_path: Path) -> None:
    timeout = httpx.Timeout(
        connect=15,
        read=HNX_DOWNLOAD_READ_TIMEOUT_SECONDS,
        write=15,
        pool=15,
    )
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/pdf,*/*;q=0.8",
        "Accept-Encoding": "identity",
    }

    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=True,
        verify=ssl.create_default_context(),
    ) as client:
        async with client.stream("GET", url, headers=headers) as response:
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            content_type = content_type.split(";", 1)[0].strip().casefold()
            if content_type != "application/pdf":
                raise ValueError(
                    "URL không trả về PDF; "
                    f"Content-Type nhận được: {content_type or 'missing'}"
                )

            length_header = response.headers.get("content-length")
            expected_length = (
                int(length_header)
                if length_header and length_header.isdigit()
                else None
            )
            bytes_written = 0
            signature_checked = False

            with temporary_path.open("wb") as output_file:
                async for chunk in response.aiter_bytes(64 * 1024):
                    if not chunk:
                        continue
                    if not signature_checked:
                        if not chunk.startswith(b"%PDF-"):
                            raise ValueError(
                                "Nội dung tải về không có chữ ký PDF hợp lệ."
                            )
                        signature_checked = True
                    output_file.write(chunk)
                    bytes_written += len(chunk)

            if not signature_checked:
                raise ValueError("PDF tải về rỗng hoặc không hợp lệ.")
            if expected_length is not None and bytes_written != expected_length:
                raise TimeoutError(
                    "PDF download was incomplete: received "
                    f"{bytes_written} of {expected_length} bytes."
                )


def _download_pdf_with_curl(url: str, temporary_path: Path) -> bool:
    """Use curl's native TLS stack and resume partial transfers when available."""
    curl_path = shutil.which("curl.exe") or shutil.which("curl")
    if curl_path is None:
        return False

    for attempt in range(1, HNX_CURL_ATTEMPTS + 1):
        headers_path = temporary_path.with_name(
            f"{temporary_path.name}.{attempt}.headers"
        )
        command = [
            curl_path,
            "--location",
            "--fail",
            "--silent",
            "--show-error",
            "--continue-at",
            "-",
            "--connect-timeout",
            "15",
            "--max-time",
            str(HNX_CURL_MAX_TIME_SECONDS),
            "--user-agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "--header",
            "Accept: application/pdf,*/*;q=0.8",
            "--header",
            "Accept-Encoding: identity",
            "--dump-header",
            str(headers_path),
            "--output",
            str(temporary_path),
            "--write-out",
            "%{http_code}\n%{content_type}\n%{size_download}\n",
            url,
        ]

        try:
            try:
                completed = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=HNX_CURL_MAX_TIME_SECONDS + 15,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                completed = subprocess.CompletedProcess(
                    command,
                    28,
                    stdout="",
                    stderr="curl process exceeded its transfer time limit",
                )

            output_lines = completed.stdout.splitlines()
            status_code = int(output_lines[0]) if output_lines and output_lines[0].isdigit() else 0
            content_type = (
                output_lines[1].split(";", 1)[0].strip().casefold()
                if len(output_lines) > 1
                else ""
            )
            response_headers = (
                headers_path.read_text(encoding="iso-8859-1", errors="replace")
                if headers_path.exists()
                else ""
            )
            content_ranges = re.findall(
                r"(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+)\s*$",
                response_headers,
            )
            content_lengths = re.findall(
                r"(?im)^content-length:\s*(\d+)\s*$",
                response_headers,
            )
            expected_total = (
                int(content_ranges[-1])
                if content_ranges
                else int(content_lengths[-1]) if status_code == 200 and content_lengths else None
            )

            if completed.returncode == 0:
                if status_code not in {200, 206}:
                    raise ValueError(
                        f"HNX trả về HTTP {status_code or 'không xác định'} khi tải PDF."
                    )
                if content_type != "application/pdf":
                    raise ValueError(
                        "URL không trả về PDF; "
                        f"Content-Type nhận được: {content_type or 'missing'}"
                    )
                if not temporary_path.is_file() or temporary_path.stat().st_size == 0:
                    raise ValueError("HNX trả về PDF rỗng.")
                if temporary_path.read_bytes()[:5] != b"%PDF-":
                    raise ValueError("Nội dung tải về không có chữ ký PDF hợp lệ.")

                actual_size = temporary_path.stat().st_size
                if expected_total is not None and actual_size != expected_total:
                    if attempt < HNX_CURL_ATTEMPTS:
                        continue
                    raise TimeoutError(
                        "PDF download remained incomplete after resume attempts: "
                        f"received {actual_size} of {expected_total} bytes."
                    )
                return True

            # curl exit 18/28/56 commonly means the server closed or stalled a
            # transfer. Keep the .part file so the next attempt can resume it.
            if completed.returncode not in {18, 28, 52, 56}:
                raise RuntimeError(
                    "curl could not download the HNX PDF: "
                    f"{completed.stderr.strip() or completed.returncode}"
                )
            if attempt == HNX_CURL_ATTEMPTS:
                received = temporary_path.stat().st_size if temporary_path.exists() else 0
                raise TimeoutError(
                    "HNX PDF transfer did not finish after resumable attempts; "
                    f"received {received} bytes. "
                    f"{completed.stderr.strip()}"
                )
            time.sleep(HNX_RETRY_DELAY_SECONDS)
        finally:
            headers_path.unlink(missing_ok=True)

    raise RuntimeError("Unreachable curl download retry state")


def download_pdf(url: str, destination: str | Path) -> Path:
    """Download and validate an HNX PDF with resumable curl or bounded HTTPX fallback."""

    output_path = Path(destination)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = output_path.with_suffix(output_path.suffix + ".part")

    try:
        if _download_pdf_with_curl(url, temporary_path):
            temporary_path.replace(output_path)
            return output_path

        for attempt in range(1, HNX_DOWNLOAD_ATTEMPTS + 1):
            try:
                asyncio.run(
                    asyncio.wait_for(
                        _download_pdf_once(url, temporary_path),
                        timeout=HNX_DOWNLOAD_TIMEOUT_SECONDS,
                    )
                )
                temporary_path.replace(output_path)
                return output_path
            except Exception as exc:
                temporary_path.unlink(missing_ok=True)
                if not _is_timeout_error(exc) or attempt == HNX_DOWNLOAD_ATTEMPTS:
                    raise
                time.sleep(HNX_RETRY_DELAY_SECONDS * attempt)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise

    raise RuntimeError("Unreachable PDF download retry state")


def fetch_article_html(article_url: str) -> str:
    """Tải nội dung HTML của một bài công bố HNX."""

    request = Request(
        article_url,
        headers={"User-Agent": "FinSight/1.0"},
    )

    with _urlopen_with_retry(request, timeout=30) as response:
        content_type = response.headers.get_content_type()

        if content_type != "text/html":
            raise ValueError(
                "URL không trả về HTML; "
                f"Content-Type nhận được: {content_type}"
            )

        html = response.read().decode("utf-8", errors="replace")

    if not html.strip():
        raise ValueError("Trang công bố HNX trả về nội dung rỗng.")

    return html


def fetch_and_inspect_article_report(
    article_url: str,
    destination: str | Path,
    *,
    company_markers: tuple[str, ...],
    period_markers: tuple[str, ...],
):
    """Tải bài công bố, chọn báo cáo tiếng Việt hợp nhất và kiểm tra PDF."""

    html = fetch_article_html(article_url)
    attachments = extract_pdf_attachments(html, article_url)
    attachment = select_vietnamese_consolidated_report(attachments)

    if attachment is None:
        raise ValueError(
            "Không tìm thấy PDF báo cáo tài chính hợp nhất tiếng Việt."
        )

    pdf_path = download_pdf(attachment.url, destination)
    quality = inspect_financial_pdf(
        pdf_path,
        company_markers=company_markers,
        period_markers=period_markers,
    )

    return attachment, pdf_path, quality


@dataclass(frozen=True)
class HnxDisclosure:
    published_at: str
    title: str
    article_id: int
    file_attach: int


class _DisclosureParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.disclosures: list[HnxDisclosure] = []
        self._cells: list[list[str]] | None = None
        self._article_id: int | None = None
        self._file_attach: int | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        attributes = dict(attrs)

        if tag.lower() == "tr":
            self._cells = []
            self._article_id = None
            self._file_attach = None

        elif tag.lower() == "td" and self._cells is not None:
            self._cells.append([])

        elif tag.lower() == "a" and self._cells is not None:
            onclick = attributes.get("onclick", "")
            match = re.search(
                r"XemChiTietDetailArticlesByID\(\s*(\d+)\s*,\s*(\d+)\s*\)",
                onclick,
            )
            if match:
                self._article_id = int(match.group(1))
                self._file_attach = int(match.group(2))

    def handle_data(self, data: str) -> None:
        if self._cells:
            self._cells[-1].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() != "tr" or self._cells is None:
            return

        cells = [
            " ".join("".join(parts).split())
            for parts in self._cells
        ]

        if self._article_id is not None and len(cells) >= 3:
            self.disclosures.append(
                HnxDisclosure(
                    published_at=cells[1],
                    title=cells[2],
                    article_id=self._article_id,
                    file_attach=self._file_attach or 1,
                )
            )

        self._cells = None
        self._article_id = None
        self._file_attach = None


def extract_disclosures(html: str) -> list[HnxDisclosure]:
    """Lấy ngày, tiêu đề và mã bài viết từ HTML danh sách công bố HNX."""
    parser = _DisclosureParser()
    parser.feed(html)
    return parser.disclosures


def fetch_company_disclosures(
    ticker: str,
    market_code: str,
    from_date: str,
    to_date: str,
    *,
    page: int = 1,
    records_per_page: int = 50,
    title: str = "",
) -> list[HnxDisclosure]:
    """Tra cứu báo cáo tài chính của một mã trên HNX."""

    url = "https://www.hnx.vn/ModuleIssuer/List/ThongTinCongBo"

    form_data = {
        "pMarketCode": market_code,
        "pNumPage": str(page),
        "pAction": "1",
        "pNhomTin": "'FIN_REPORT'",
        "pTieuDeTin": title,
        "pStockCode": ticker.upper(),
        "pFromDate": from_date,
        "pToDate": to_date,
        "pOrderBy": "",
        "pNumRecord": str(records_per_page),
    }

    request = Request(
        url,
        data=urlencode(form_data).encode("utf-8"),
        headers={
            "User-Agent": "FinSight/1.0",
            "Referer": (
                "https://www.hnx.vn/vi-vn/cophieu-etfs/"
                f"chi-tiet-chung-khoan-uc-{ticker.upper()}.html?_des_tab=3"
            ),
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        },
        method="POST",
    )

    with _urlopen_with_retry(request, timeout=30) as response:
        html = response.read().decode("utf-8", errors="replace")

    return extract_disclosures(html)


def fetch_disclosure_attachments(
    article_id: int,
    file_attach: int = 1,
) -> list[HnxPdfAttachment]:
    """Lấy danh sách PDF đính kèm của một công bố HNX."""

    endpoint = (
        "https://www.hnx.vn/"
        "ModuleArticles/ArticlesCPEtfs/PopupTinCongBoDetail"
    )
    form_data = urlencode({
        "pArticlesID": str(article_id),
        "pFileAttach": str(file_attach),
    }).encode("utf-8")

    request = Request(
        endpoint,
        data=form_data,
        headers={
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "User-Agent": "Mozilla/5.0",
        },
        method="POST",
    )

    with _urlopen_with_retry(request, timeout=30) as response:
        html = response.read().decode("utf-8", errors="replace")

    return extract_pdf_attachments(html, "https://www.hnx.vn/")