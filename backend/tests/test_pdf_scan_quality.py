from pathlib import Path

import pytest

from app.services.pdf_quality_service import inspect_financial_pdf


PDF_PATH = (
    Path(__file__).resolve().parents[1]
    / "storage"
    / "hnx_consolidated_q1_2026.pdf"
)


def test_scanned_financial_pdf_uses_ocr_and_passes_quality_gate() -> None:
    if not PDF_PATH.is_file():
        pytest.fail(f"Không tìm thấy PDF scan mẫu: {PDF_PATH}")

    result = inspect_financial_pdf(
        PDF_PATH,
        company_markers=("hoa binh", "hbc"),
        period_markers=("quy i", "2026"),
    )

    assert result.extraction_mode in ("OCR", "MIXED")
    assert result.ocr_pages > 0
    assert result.readable_pages >= 3
    assert result.accepted, result.issues