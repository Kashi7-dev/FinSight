import base64
import os
from io import BytesIO
from pathlib import Path

from google import genai
from pypdf import PdfReader, PdfWriter

from app.schemas.llm_extraction import FinancialExtractionResult


def extract_financial_items_from_pages(
    pdf_path: str | Path,
    page_numbers: list[int],
    ocr_text_by_page: dict[int, str],
    statement_type: str,
) -> FinancialExtractionResult:
    """
    Gửi một nhóm trang PDF cùng văn bản OCR cho Gemini.
    page_numbers bắt đầu từ 1, giống số trang lưu trong DocumentChunk.
    """
    if not page_numbers:
        raise ValueError("page_numbers cannot be empty")

    pdf_path = Path(pdf_path)
    reader = PdfReader(str(pdf_path))
    selected_pages = sorted(set(page_numbers))

    # Tạo PDF tạm trong bộ nhớ, chỉ gồm các trang cần trích xuất.
    writer = PdfWriter()

    for page_number in selected_pages:
        if page_number < 1 or page_number > len(reader.pages):
            raise ValueError(f"Invalid PDF page number: {page_number}")

        writer.add_page(reader.pages[page_number - 1])

    pdf_buffer = BytesIO()
    writer.write(pdf_buffer)
    pdf_base64 = base64.b64encode(pdf_buffer.getvalue()).decode("ascii")

    # Đính số trang gốc vào văn bản OCR để LLM trả đúng source_page.
    ocr_context_parts = []

    for page_number in selected_pages:
        page_text = ocr_text_by_page.get(page_number, "").strip()
        ocr_context_parts.append(
            f"[ORIGINAL PDF PAGE {page_number}]\n{page_text}"
        )

    ocr_context = "\n\n".join(ocr_context_parts)

    prompt = f"""
You extract financial statement line items from a company's report.

Statement type: {statement_type}
Original PDF pages provided: {selected_pages}

Use both the PDF page images and OCR text below.
The PDF contains only the selected pages, in the same order as listed above.
Use the ORIGINAL PDF page number in source_page, not the page's position
inside this shortened PDF.

OCR text:
{ocr_context}

Rules:
- Extract only financial line items that have a value in the source.
- Create a separate item for each reporting period/value column.
- Preserve the original label and exact displayed value text.
- Set normalized_code only when the line item's meaning is clear.
- Do not calculate, guess, or fill in unreadable values.
- If a value cannot be read, use value_status="EXTRACTION_FAILED"
  and value=null.
- Include a short evidence passage from the source for each item.
- Do not treat headings or subtotal formulas without a displayed value
  as financial values.
"""

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured")

    client = genai.Client(api_key=api_key)
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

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
        raise RuntimeError("Gemini returned an empty response")

    # Pydantic parses and validates the JSON against our schema.
    return FinancialExtractionResult.model_validate_json(
        response.output_text
    )