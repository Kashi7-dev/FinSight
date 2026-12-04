import base64
import os
import re
from io import BytesIO
from pathlib import Path

import httpx
from google import genai
from google.genai import types
from google.genai._interactions import APIConnectionError, APIStatusError, APITimeoutError
from google.genai.errors import APIError, ContinuationInterruptedError
from pydantic import ValidationError
from pypdf import PdfReader, PdfWriter

from app.schemas.llm_extraction import FinancialExtractionResult
from app.services.gemini_quota import quota_guidance


GEMINI_REQUEST_TIMEOUT_SECONDS = 120.0


class GeminiExtractionError(RuntimeError):
    """An extraction error safe to display in the report's status."""

    def __init__(self, message: str, *, status_code: int | None = None, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class GeminiExtractionFormatError(GeminiExtractionError):
    """Gemini returned output that could not be parsed or validated."""


def _gemini_api_error(code: int, detail: str = "") -> GeminiExtractionError:
    if code == 429:
        message = "Gemini đang giới hạn lượt gọi hoặc hạn mức sử dụng. Hãy kiểm tra Rate Limits trong Google AI Studio."
    elif code in (401, 403) or (code == 400 and "api key" in detail.lower()):
        message = "Gemini từ chối xác thực hoặc quyền truy cập. Hãy kiểm tra cấu hình API key."
    elif code == 402:
        message = "Gemini báo hết số dư thanh toán. Hãy kiểm tra Billing trong Google AI Studio."
    elif code == 404:
        message = "Gemini không tìm thấy mô hình đang cấu hình. Hãy kiểm tra GEMINI_MODEL."
    elif code in (408, 504):
        message = "Gemini phản hồi quá chậm. Hãy thử trích xuất lại sau."
    elif code >= 500:
        message = "Dịch vụ Gemini tạm thời gặp lỗi. Hãy thử trích xuất lại sau."
    else:
        message = "Gemini từ chối yêu cầu trích xuất. Hãy kiểm tra định dạng tài liệu và cấu hình mô hình."
    return GeminiExtractionError(f"{message} (HTTP {code})", status_code=code)


def _gemini_request_error(exc: BaseException | None) -> GeminiExtractionError:
    if (isinstance(exc, APIError) and exc.code == 429) or (
        isinstance(exc, APIStatusError) and exc.status_code == 429
    ):
        payload = exc.details if isinstance(exc, APIError) else exc.body
        message, delay = quota_guidance(payload, getattr(exc.response, "headers", None))
        return GeminiExtractionError(f"{message} (HTTP 429)", status_code=429, retry_after=delay)
    if isinstance(exc, APIError):
        return _gemini_api_error(exc.code, exc.message or "")
    if isinstance(exc, APIStatusError):
        return _gemini_api_error(exc.status_code, str(exc))
    if isinstance(exc, (APITimeoutError, httpx.TimeoutException, TimeoutError)):
        return GeminiExtractionError("Hết thời gian chờ Gemini phản hồi. Hãy thử trích xuất lại sau.")
    if isinstance(exc, (APIConnectionError, httpx.TransportError)):
        return GeminiExtractionError("Không kết nối được với Gemini. Hãy kiểm tra kết nối mạng của worker.")
    return GeminiExtractionError("Gemini chưa trả về đầy đủ dữ liệu trích xuất. Hãy thử lại sau.")


_CONTINUATION_NOTE = re.compile(
    r"\s*\(\s*mang\s+(?:sang\s+trang\s+sau|từ\s+trang\s+trước\s+sang)\s*\)",
    flags=re.IGNORECASE,
)


def _normalize_continuation_label(label: str) -> str:
    """Bỏ ghi chú nối trang để so sánh nhãn khoản mục."""
    label = _CONTINUATION_NOTE.sub("", label)
    return " ".join(label.casefold().split())


def _has_continuation_note(label: str) -> bool:
    return bool(_CONTINUATION_NOTE.search(label))


def _is_duplicate_continuation(left, right) -> bool:
    """Chỉ nhận là trùng khi hai dòng lặp lại qua hai trang liền nhau."""
    if left.source_page is None or right.source_page is None:
        return False

    pages_are_adjacent = abs(left.source_page - right.source_page) == 1
    has_continuation_note = (
        _has_continuation_note(left.raw_label)
        or _has_continuation_note(right.raw_label)
    )

    return (
        pages_are_adjacent
        and has_continuation_note
        and left.statement_type == right.statement_type
        and left.item_code == right.item_code
        and _normalize_continuation_label(left.raw_label)
        == _normalize_continuation_label(right.raw_label)
        and left.period_end == right.period_end
        and left.raw_value_text == right.raw_value_text
        and left.value == right.value
        and left.unit == right.unit
        and left.value_status == right.value_status
    )


def _deduplicate_continuation_items(items):
    """Giữ một bản của dòng được in lặp ở đầu/cuối trang."""
    kept_items = []
    removed_count = 0

    for item in items:
        duplicate_index = next(
            (
                index
                for index, kept in enumerate(kept_items)
                if _is_duplicate_continuation(kept, item)
            ),
            None,
        )

        if duplicate_index is None:
            kept_items.append(item)
            continue

        # Giữ bản ở trang có số nhỏ hơn, tức bản xuất hiện trước.
        kept = kept_items[duplicate_index]
        if item.source_page < kept.source_page:
            kept_items[duplicate_index] = item

        removed_count += 1

    return kept_items, removed_count


def extract_financial_items_from_pdf(
    pdf_path: str | Path,
    source_pages: list[int],
    *,
    expected_statement_type: str | None = None,
) -> FinancialExtractionResult:
    """
    Chỉ gửi các trang báo cáo tài chính được chọn cho Gemini.
    source_pages dùng số trang PDF gốc, bắt đầu từ 1.
    """
    path = Path(pdf_path)

    if not path.is_file():
        raise FileNotFoundError(f"PDF file was not found: {path}")

    if not source_pages:
        raise ValueError("source_pages must contain at least one page.")

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise GeminiExtractionError("Chưa cấu hình GEMINI_API_KEY cho worker FinSight.", status_code=401)

    model_name = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

    reader = PdfReader(str(path))
    total_pages = len(reader.pages)

    # Loại số trang trùng lặp, đồng thời giữ thứ tự tăng dần.
    selected_pages = sorted(set(source_pages))

    if any(page < 1 or page > total_pages for page in selected_pages):
        raise ValueError(
            f"source_pages must be between 1 and {total_pages}."
        )

    # Tạo PDF con trong RAM. pypdf dùng chỉ số bắt đầu từ 0,
    # còn người dùng và Gemini được hướng dẫn số trang từ 1.
    writer = PdfWriter()
    for source_page in selected_pages:
        writer.add_page(reader.pages[source_page - 1])

    pdf_buffer = BytesIO()
    writer.write(pdf_buffer)
    pdf_base64 = base64.b64encode(
        pdf_buffer.getvalue()
    ).decode("utf-8")

    page_mapping = "\n".join(
        f"PDF page {index} in the attached document "
        f"is original PDF page {source_page}."
        for index, source_page in enumerate(selected_pages, start=1)
    )

    statement_names = {
        "BALANCE_SHEET": "balance sheet",
        "INCOME_STATEMENT": "income statement",
        "CASH_FLOW": "cash flow statement",
    }
    if expected_statement_type is not None and expected_statement_type not in statement_names:
        raise ValueError(f"Unsupported statement type: {expected_statement_type}")
    statement_scope = (
        f"Extract only the {statement_names[expected_statement_type]} "
        f"({expected_statement_type}) from these pages. Ignore items from other statements."
        if expected_statement_type
        else "Extract the primary balance sheet, income statement, and cash flow statement."
    )

    prompt = f"""
You are extracting financial statement line items from a Vietnamese
non-financial company's consolidated financial report.

The attached PDF contains selected pages from the original report.
Use this page mapping when filling source_page:
{page_mapping}

{statement_scope}
Do not extract auditor opinions, management discussion, or note disclosures.

For each reported line item and each reporting-period column:
- Keep the original item label in raw_label and the printed account code in item_code.
- Keep subtotal rows and detail rows separate, even when labels repeat; for example,
  account code 140 is the inventory subtotal and 141 is its detail.
- Keep the printed amount exactly as shown in raw_value_text.
- Convert the amount to a numeric value without thousands separators.
- For amounts in parentheses, return a negative numeric value.
- Preserve the reported unit and currency.
- Set period_end from the date printed above that value's column; do not substitute
  the report's period_start or assign one column's date to another column.
- Return the correct statement_type.
- Return the original physical PDF page number in source_page,
  using the page mapping above.
- Include a short evidence excerpt that supports the extracted item.
- Do not infer missing amounts or invent line items.

If a value or period cannot be read reliably, follow the output schema's
missing-value rules and add a warning.
"""

    try:
        with genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=int(GEMINI_REQUEST_TIMEOUT_SECONDS * 1000),
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        ) as client:
            response = client.interactions.create(
                model=model_name,
                input=[
                    {"type": "document", "data": pdf_base64, "mime_type": "application/pdf"},
                    {"type": "text", "text": prompt},
                ],
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": FinancialExtractionResult.model_json_schema(),
                },
                store=False,
                timeout=GEMINI_REQUEST_TIMEOUT_SECONDS,
            )
    except ContinuationInterruptedError as exc:
        # The SDK wraps timeout/status failures after a partial model response.
        raise _gemini_request_error(exc.__cause__) from None
    except (APIError, APIStatusError, APIConnectionError, httpx.TransportError, TimeoutError) as exc:
        raise _gemini_request_error(exc) from None

    if not response.output_text:
        raise GeminiExtractionError("Gemini trả về kết quả trích xuất trống.")

    try:
        result = FinancialExtractionResult.model_validate_json(response.output_text)
    except ValidationError:
        raise GeminiExtractionFormatError("Gemini trả về dữ liệu trích xuất sai định dạng.") from None

    if any(
        item.source_page not in selected_pages
        or (expected_statement_type is not None and item.statement_type != expected_statement_type)
        or len(item.item_code or "") > 100
        or len(item.raw_value_text or "") > 100
        or (item.value is not None and (abs(item.value) >= 10 ** 18 or item.value.normalize().as_tuple().exponent < -6))
        for item in result.items
    ):
        raise GeminiExtractionError("Gemini trả về khoản mục có trang, loại bảng hoặc giá trị không hợp lệ.")

    items, removed_count = _deduplicate_continuation_items(result.items)

    if removed_count:
        warnings = list(result.warnings or [])
        warnings.append(
            f"Removed {removed_count} repeated continuation item(s)."
        )
        result = result.model_copy(
            update={
                "items": items,
                "warnings": warnings,
            }
        )
    return result