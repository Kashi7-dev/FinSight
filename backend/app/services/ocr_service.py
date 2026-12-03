import logging
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium
import pytesseract
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from app.services.pdfium_runtime import PDFIUM_LOCK, render_page_image


logger = logging.getLogger(__name__)
OCR_DPI = 200
OCR_MAX_WORKERS = 4
MIN_NATIVE_TEXT_CHARS = 20

tesseract_path = os.getenv("TESSERACT_CMD") or shutil.which("tesseract")
if tesseract_path or os.name == "nt":
    pytesseract.pytesseract.tesseract_cmd = (
        tesseract_path or r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    )


class PdfExtractionError(RuntimeError):
    """An extraction failure whose message can be shown to the user."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


def _open_ocr_document(data: bytes) -> pdfium.PdfDocument:
    with PDFIUM_LOCK:
        try:
            return pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            if exc.err_code != pdfium.raw.FPDF_ERR_FORMAT:
                raise

    # Rebuild the page tree and cross-references in memory if PDFium rejects it.
    # Page order is unchanged and the uploaded PDF remains the source of record.
    logger.warning("PDFium rejected the original PDF structure; rebuilding for OCR")
    try:
        reader = PdfReader(BytesIO(data))
        buffer = BytesIO()
        writer = PdfWriter()
        writer.append_pages_from_reader(reader)
        writer.write(buffer)
        with PDFIUM_LOCK:
            document = pdfium.PdfDocument(buffer.getvalue())
            if len(document) != len(reader.pages):
                document.close()
                raise PdfExtractionError("Bản dựng lại PDF có số trang khác tệp gốc.")
            return document
    except (PdfReadError, pdfium.PdfiumError) as exc:
        raise PdfExtractionError(
            "Không mở được cấu trúc PDF để trích xuất. Hãy kiểm tra hoặc xuất lại tệp PDF."
        ) from exc


def _ocr_missing_pages(
    pdf_path: Path,
    page_indexes: list[int],
    *,
    data: bytes | None = None,
    preserve_layout: bool = False,
) -> dict[int, str]:
    """Open once and render on the calling thread; only Tesseract uses the pool."""
    if not page_indexes:
        return {}

    def recognize(image):
        try:
            return pytesseract.image_to_string(
                image,
                lang="vie+eng",
                config="--psm 6 -c preserve_interword_spaces=1" if preserve_layout else "--psm 3",
                timeout=45,
            ).strip()
        except pytesseract.TesseractNotFoundError:
            raise PdfExtractionError("Chưa tìm thấy Tesseract trên máy chạy worker.") from None
        except pytesseract.TesseractError:
            raise PdfExtractionError("Tesseract không đọc được ảnh. Hãy kiểm tra dữ liệu ngôn ngữ vie và eng.") from None
        except RuntimeError as exc:
            if "timeout" not in str(exc).lower():
                raise
            raise PdfExtractionError("OCR quá thời gian đọc một trang PDF.", retryable=True) from None
        finally:
            image.close()

    try:
        document = _open_ocr_document(pdf_path.read_bytes() if data is None else data)
    except pdfium.PdfiumError as exc:
        raise PdfExtractionError("Không mở được PDF để nhận diện chữ.") from exc

    results: dict[int, str] = {}
    try:
        with ThreadPoolExecutor(
            max_workers=min(OCR_MAX_WORKERS, len(page_indexes)),
            thread_name_prefix="finsight-ocr",
        ) as executor:
            # Bound the number of rendered images held in memory.
            for offset in range(0, len(page_indexes), OCR_MAX_WORKERS):
                pending = {}
                for page_index in page_indexes[offset:offset + OCR_MAX_WORKERS]:
                    with PDFIUM_LOCK:
                        page = document[page_index]
                        try:
                            image = render_page_image(page, scale=OCR_DPI / 72, grayscale=True)
                        finally:
                            page.close()
                    pending[page_index] = executor.submit(recognize, image)
                results.update((index, future.result()) for index, future in pending.items())
    finally:
        with PDFIUM_LOCK:
            document.close()

    return results


def extract_pdf_pages_with_ocr(pdf_path: str | Path) -> list[dict[str, int | str]]:
    pdf_path = Path(pdf_path)
    data = pdf_path.read_bytes()
    try:
        source_pages = list(PdfReader(BytesIO(data)).pages)
    except PdfReadError as exc:
        raise PdfExtractionError("PDF không đọc được hoặc đang được bảo vệ bằng mật khẩu.") from exc
    if not source_pages:
        raise PdfExtractionError("PDF không có trang để trích xuất.")

    native_text: dict[int, str] = {}
    scan_indexes: list[int] = []
    for page_index, source_page in enumerate(source_pages):
        try:
            text = (source_page.extract_text() or "").strip()
        except PdfReadError:
            text = ""
        native_text[page_index] = text
        if sum(char.isalnum() for char in text) < MIN_NATIVE_TEXT_CHARS:
            scan_indexes.append(page_index)

    scan_text = _ocr_missing_pages(pdf_path, scan_indexes, data=data)
    return [
        {
            "page_number": index + 1,
            "text": scan_text.get(index) or native_text[index],
            "extraction_method": "OCR" if scan_text.get(index) or not native_text[index] else "PDF_TEXT",
        }
        for index in range(len(source_pages))
    ]
