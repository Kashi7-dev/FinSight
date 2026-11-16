import base64
import os
from io import BytesIO
from pathlib import Path
import re
from google import genai
from pypdf import PdfReader, PdfWriter

from app.schemas.llm_extraction import FinancialExtractionResult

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
        raise RuntimeError("GEMINI_API_KEY is not configured.")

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

    prompt = f"""
You are extracting financial statement line items from a Vietnamese
non-financial company's consolidated financial report.

The attached PDF contains selected pages from the original report.
Use this page mapping when filling source_page:
{page_mapping}

Extract only the primary financial statements:
1. Balance sheet: BALANCE_SHEET
2. Income statement: INCOME_STATEMENT
3. Cash flow statement: CASH_FLOW

Do not extract auditor opinions, management discussion, or note disclosures.

For each reported line item and each reporting-period column:
- Keep the original item label in raw_label.
- Keep the printed amount exactly as shown in raw_value_text.
- Convert the amount to a numeric value without thousands separators.
- For amounts in parentheses, return a negative numeric value.
- Preserve the reported unit and currency.
- Return the correct statement_type.
- Return the original physical PDF page number in source_page,
  using the page mapping above.
- Include a short evidence excerpt that supports the extracted item.
- Do not infer missing amounts or invent line items.

If a value or period cannot be read reliably, follow the output schema's
missing-value rules and add a warning.
"""

    client = genai.Client(api_key=api_key)

    response = client.interactions.create(
        model=model_name,
        input=[
            {
                "type": "document",
                "data": pdf_base64,
                "mime_type": "application/pdf",
            },
            {
                "type": "text",
                "text": prompt,
            },
        ],
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": FinancialExtractionResult.model_json_schema(),
        },
    )

    if not response.output_text:
        raise RuntimeError("Gemini returned an empty extraction response.")

    result = FinancialExtractionResult.model_validate_json(
    response.output_text
)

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