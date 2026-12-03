from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Lock
from time import sleep

from pypdf import PdfWriter

from app.services import ocr_service, pdf_quality_service


class _Image:
    def copy(self):
        return _Image()

    def close(self):
        return None


class _Bitmap:
    def __init__(self, monitor):
        self.monitor = monitor

    def to_pil(self):
        return self.monitor.call(_Image)

    def close(self):
        self.monitor.call(lambda: None)


class _TextPage:
    def __init__(self, monitor):
        self.monitor = monitor

    def get_text_range(self):
        return self.monitor.call(lambda: "")

    def close(self):
        self.monitor.call(lambda: None)


class _Page:
    def __init__(self, monitor):
        self.monitor = monitor

    def render(self, **kwargs):
        return self.monitor.call(lambda: _Bitmap(self.monitor))

    def get_textpage(self):
        return self.monitor.call(lambda: _TextPage(self.monitor))

    def close(self):
        self.monitor.call(lambda: None)


class _Document:
    def __init__(self, monitor):
        self.monitor = monitor
        self.monitor.call(lambda: None)

    def __len__(self):
        return self.monitor.call(lambda: 1)

    def __getitem__(self, page_index):
        return self.monitor.call(lambda: _Page(self.monitor))

    def close(self):
        self.monitor.call(lambda: None)


class _PdfiumCallMonitor:
    """Fail the test if mocked PDFium calls overlap between threads."""

    def __init__(self):
        self._guard = Lock()
        self._active = 0
        self.overlap_detected = False

    def call(self, operation):
        with self._guard:
            if self._active:
                self.overlap_detected = True
            self._active += 1

        try:
            sleep(0.002)
            return operation()
        finally:
            with self._guard:
                self._active -= 1


def test_pdfium_calls_are_serialized_across_ocr_and_quality_checks(
    monkeypatch,
    tmp_path,
):
    monitor = _PdfiumCallMonitor()
    monkeypatch.setattr(
        ocr_service.pdfium,
        "PdfDocument",
        lambda path: _Document(monitor),
    )
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_string",
        lambda image, **kwargs: "Vietnamese financial report text",
    )

    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-" + b"x" * 10_100)
    tesseract_path = tmp_path / "tesseract.exe"
    tesseract_path.write_bytes(b"test")
    monkeypatch.setenv("TESSERACT_CMD", str(tesseract_path))
    monkeypatch.setattr(ocr_service.pytesseract.pytesseract, "tesseract_cmd", "")

    with ThreadPoolExecutor(max_workers=2) as executor:
        ocr_future = executor.submit(
            ocr_service._ocr_missing_pages,
            pdf_path,
            [0, 1],
        )
        quality_future = executor.submit(
            pdf_quality_service.inspect_financial_pdf,
            pdf_path,
            company_markers=("financial report",),
            period_markers=("2024",),
            require_consolidated=False,
        )
        ocr_result = ocr_future.result()
        quality_result = quality_future.result()

    assert ocr_result == {
        0: "Vietnamese financial report text",
        1: "Vietnamese financial report text",
    }
    assert quality_result.page_count == 1
    assert monitor.overlap_detected is False


def test_ocr_rebuilds_pdf_data_after_pdfium_format_error(monkeypatch, tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(width=120, height=90)
    writer.add_blank_page(width=130, height=100)
    buffer = BytesIO()
    writer.write(buffer)
    original = buffer.getvalue()
    path = tmp_path / "signed-scan.pdf"
    path.write_bytes(original)
    real_open = ocr_service.pdfium.PdfDocument
    opened = []

    def reject_original_structure_once(data):
        opened.append(data)
        if len(opened) == 1:
            raise ocr_service.pdfium.PdfiumError(
                "PDFium data format error",
                err_code=ocr_service.pdfium.raw.FPDF_ERR_FORMAT,
            )
        return real_open(data)

    monkeypatch.setattr(ocr_service.pdfium, "PdfDocument", reject_original_structure_once)
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_string",
        lambda image, **kwargs: f"Image width: {image.width}",
    )

    pages = ocr_service.extract_pdf_pages_with_ocr(path)

    assert len(opened) == 2
    assert opened[0] == original
    assert path.read_bytes() == original
    assert [p["page_number"] for p in pages] == [1, 2]
    assert [p["text"] for p in pages] == ["Image width: 334", "Image width: 362"]
