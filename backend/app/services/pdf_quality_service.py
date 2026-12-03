import os
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pypdfium2 as pdfium
import pytesseract

from app.services.pdfium_runtime import PDFIUM_LOCK, render_page_image


ExtractionMode = Literal["TEXT", "OCR", "MIXED", "UNKNOWN"]


@dataclass
class PdfQualityResult:
    accepted: bool
    extraction_mode: ExtractionMode
    page_count: int
    native_text_pages: int
    ocr_pages: int
    readable_pages: int
    issues: list[str]
    extracted_text: str


TESSERACT_DEFAULT_PATH = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)
MIN_NATIVE_TEXT_CHARS = 20
MIN_READABLE_PAGES = 3


def _normalize_text(text: str) -> str:
    text = text.casefold().replace("đ", "d")
    text = unicodedata.normalize("NFD", text)
    text = "".join(
        char
        for char in text
        if unicodedata.category(char) != "Mn"
    )
    return " ".join(text.split())


def inspect_financial_pdf(
    pdf_path: str | Path,
    *,
    company_markers: tuple[str, ...],
    period_markers: tuple[str, ...],
    require_consolidated: bool = True,
) -> PdfQualityResult:
    """Đọc PDF bằng text layer hoặc OCR rồi kiểm tra nội dung cơ bản."""

    path = Path(pdf_path)
    issues: list[str] = []

    if not path.is_file():
        raise FileNotFoundError(f"Không tìm thấy PDF: {path}")

    if path.stat().st_size <= 10_000:
        issues.append("PDF có dung lượng bất thường nhỏ.")

    with path.open("rb") as pdf_file:
        if pdf_file.read(5) != b"%PDF-":
            raise ValueError(f"Tệp không có chữ ký PDF hợp lệ: {path}")

    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(str(path))
        page_count = len(document)

    tesseract_path = Path(
        os.getenv("TESSERACT_CMD") or shutil.which("tesseract") or TESSERACT_DEFAULT_PATH
    )
    page_texts: list[str] = []
    native_text_pages = 0
    ocr_pages = 0

    try:
        if page_count == 0:
            raise ValueError("PDF không có trang.")
        for page_index in range(page_count):
            image = None
            with PDFIUM_LOCK:
                page = document[page_index]
                try:
                    text_page = page.get_textpage()
                    try:
                        text = text_page.get_text_range()
                    finally:
                        text_page.close()

                    if (
                        len(text.strip()) < MIN_NATIVE_TEXT_CHARS
                        and tesseract_path.is_file()
                    ):
                        image = render_page_image(page, scale=2)
                finally:
                    page.close()

            if len(text.strip()) >= MIN_NATIVE_TEXT_CHARS:
                native_text_pages += 1
            else:
                ocr_pages += 1

                if not tesseract_path.is_file():
                    issues.append(
                        "Không tìm thấy Tesseract tại "
                        f"{tesseract_path}; không thể OCR trang "
                        f"{page_index + 1}."
                    )
                    page_texts.append("")
                    continue

                pytesseract.pytesseract.tesseract_cmd = str(tesseract_path)

                try:
                    text = pytesseract.image_to_string(
                        image,
                        lang="vie+eng",
                    )
                finally:
                    if image is not None:
                        image.close()

            page_texts.append(text)
    finally:
        with PDFIUM_LOCK:
            document.close()

    readable_pages = sum(
        len(text.strip()) >= MIN_NATIVE_TEXT_CHARS
        for text in page_texts
    )
    all_text = "\n".join(page_texts)
    normalized_text = _normalize_text(all_text)

    if readable_pages < MIN_READABLE_PAGES:
        issues.append(
            "Không đọc được văn bản trên ít nhất "
            f"{MIN_READABLE_PAGES} trang."
        )

    normalized_company_markers = tuple(
        _normalize_text(marker)
        for marker in company_markers
        if marker.strip()
    )

    if not normalized_company_markers or not all(
        marker in normalized_text
        for marker in normalized_company_markers
    ):
        issues.append("Không nhận diện đủ dấu hiệu tên công ty mong đợi.")

    normalized_period_markers = tuple(
        _normalize_text(marker)
        for marker in period_markers
        if marker.strip()
    )
    if not any(
        marker in normalized_text
        for marker in normalized_period_markers
    ):
        issues.append("Không nhận diện được kỳ báo cáo mong đợi.")

    if require_consolidated and "hop nhat" not in normalized_text:
        issues.append("Không nhận diện được báo cáo hợp nhất.")

    balance_sheet_found = (
        "tinh hinh tai chinh hop nhat" in normalized_text
        or "bang can doi ke toan hop nhat" in normalized_text
    )
    income_statement_found = (
        "ket qua hoat dong kinh doanh hop nhat" in normalized_text
    )
    cash_flow_found = "luu chuyen tien te hop nhat" in normalized_text

    if not balance_sheet_found:
        issues.append("Không tìm thấy báo cáo tình hình tài chính/bảng cân đối.")

    if not income_statement_found:
        issues.append("Không tìm thấy báo cáo kết quả hoạt động kinh doanh.")

    if not cash_flow_found:
        issues.append("Không tìm thấy báo cáo lưu chuyển tiền tệ.")

    if native_text_pages and ocr_pages:
        extraction_mode: ExtractionMode = "MIXED"
    elif native_text_pages:
        extraction_mode = "TEXT"
    elif ocr_pages:
        extraction_mode = "OCR"
    else:
        extraction_mode = "UNKNOWN"

    return PdfQualityResult(
        accepted=not issues,
        extraction_mode=extraction_mode,
        page_count=page_count,
        native_text_pages=native_text_pages,
        ocr_pages=ocr_pages,
        readable_pages=readable_pages,
        issues=issues,
        extracted_text=all_text,
    )