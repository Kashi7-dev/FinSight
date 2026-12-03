import unicodedata
from pathlib import Path
import pypdfium2 as pdfium
import pytesseract
import pytest


TESSERACT_PATH = Path(
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

PDF_SAMPLES = [
    {
        "name": "HBC scanned report",
        "path": (
            Path(__file__).resolve().parents[1]
            / "storage"
            / "hnx_consolidated_q1_2026.pdf"
        ),
        "company_markers": ("hoa binh", "hbc"),
        "period_markers": ("quy i", "2026"),
        "expected_mode": "ocr",
    },
    {
        "name": "VNCC scanned report",
        "path": (
            Path(__file__).resolve().parents[1]
            / "storage"
            / "hnx_text_q1_2026.pdf"
        ),
        "company_markers": ("tong cong ty tu van xay dung viet nam",),
        "period_markers": (
            "31/03/2026",
            "31 thang 03 nam 2026",
            "31 thang 3 nam 2026",
        ),
        "expected_mode": "ocr",
    },
]


def normalize_text(text: str) -> str:
    text = text.casefold().replace("đ", "d")
    text = unicodedata.normalize("NFD", text)
    text = "".join(
        char
        for char in text
        if unicodedata.category(char) != "Mn"
    )
    return " ".join(text.split())


def extract_pdf_text(sample: dict) -> tuple[str, int, int, int]:
    pdf_path = sample["path"]

    if not pdf_path.is_file():
        pytest.fail(f"Không tìm thấy PDF mẫu: {pdf_path}")

    if pdf_path.stat().st_size <= 10_000:
        pytest.fail(f"PDF có dung lượng quá nhỏ: {pdf_path}")

    with pdf_path.open("rb") as pdf_file:
        if pdf_file.read(5) != b"%PDF-":
            pytest.fail(f"Tệp không có chữ ký PDF hợp lệ: {pdf_path}")

    document = pdfium.PdfDocument(str(pdf_path))
    page_count = len(document)

    if page_count <= 5:
        pytest.fail(f"PDF có quá ít trang: {page_count}")

    native_text_pages = 0
    ocr_pages = 0
    page_texts = []

    for page_index in range(page_count):
        page = document[page_index]
        text_page = page.get_textpage()
        text = text_page.get_text_range()

        if len(text.strip()) >= 20:
            native_text_pages += 1
        else:
            if not TESSERACT_PATH.is_file():
                pytest.fail(
                    f"Không tìm thấy Tesseract tại {TESSERACT_PATH}"
                )

            pytesseract.pytesseract.tesseract_cmd = str(TESSERACT_PATH)
            image = page.render(scale=2).to_pil()
            text = pytesseract.image_to_string(
                image,
                lang="vie+eng",
            )
            ocr_pages += 1

        page_texts.append(text)

    return (
        "\n".join(page_texts),
        page_count,
        native_text_pages,
        ocr_pages,
    )


@pytest.mark.parametrize(
    "sample",
    PDF_SAMPLES,
    ids=[sample["name"] for sample in PDF_SAMPLES],
)
def test_hnx_financial_report_pdf_quality(sample: dict) -> None:
    raw_text, page_count, native_pages, ocr_pages = extract_pdf_text(sample)
    report_text = normalize_text(raw_text)

    readable_pages = sum(
        bool(text.strip())
        for text in raw_text.split("\n")
    )
    assert report_text, "Không đọc được nội dung từ PDF"

    for marker in sample["company_markers"]:
        assert marker in report_text, (
            f"Không nhận diện được công ty: {marker}"
        )

    assert any(
        marker in report_text
        for marker in sample["period_markers"]
    ), "Không nhận diện được kỳ báo cáo dự kiến"

    assert "bao cao tai chinh hop nhat" in report_text, (
        "Không nhận diện được báo cáo tài chính hợp nhất"
    )

    assert (
        "tinh hinh tai chinh hop nhat" in report_text
        or "bang can doi ke toan hop nhat" in report_text
    ), "Không tìm thấy báo cáo tình hình tài chính/bảng cân đối"

    assert "ket qua hoat dong kinh doanh hop nhat" in report_text, (
        "Không tìm thấy báo cáo kết quả hoạt động kinh doanh"
    )

    assert "luu chuyen tien te hop nhat" in report_text, (
        "Không tìm thấy báo cáo lưu chuyển tiền tệ"
    )

    if sample["expected_mode"] == "ocr":
        assert ocr_pages > 0, "Mẫu scan không kích hoạt nhánh OCR"
    else:
        assert native_pages > 0, (
            "Mẫu PDF văn bản không kích hoạt nhánh trích chữ trực tiếp"
        )

    print(
        f"{sample['name']}: {page_count} trang; "
        f"{native_pages} trang trích chữ trực tiếp; "
        f"{ocr_pages} trang OCR."
    )