import re
import unicodedata
from typing import Any


STATEMENT_HEADINGS = {
    "BALANCE_SHEET": (
        "bang can doi ke toan",
        "bao cao tinh hinh tai chinh",
        "consolidated balance sheet",
        "statement of financial position",
    ),
    "INCOME_STATEMENT": (
        "bao cao ket qua hoat dong kinh doanh",
        "consolidated statement of income",
        "statement of income",
        "income statement",
    ),
    "CASH_FLOW": (
        "bao cao luu chuyen tien te",
        "consolidated statement of cash flows",
        "statement of cash flows",
        "cash flow statement",
    ),
}

NOTES_HEADINGS = (
    "thuyet minh bao cao tai chinh",
    "notes to the consolidated financial statements",
    "notes to financial statements",
)


def _normalize_text(text: str) -> str:
    """Chuẩn hóa chữ thường, bỏ dấu tiếng Việt và khoảng trắng thừa."""
    normalized = text.lower().replace("đ", "d")
    normalized = unicodedata.normalize("NFD", normalized)

    normalized = "".join(
        character
        for character in normalized
        if unicodedata.category(character) != "Mn"
    )

    return re.sub(r"\s+", " ", normalized).strip()


def _find_statement_type(text: str) -> str | None:
    """
    Chỉ tìm tiêu đề ở phần đầu trang để tránh nhầm
    nội dung diễn giải trong báo cáo kiểm toán hoặc thuyết minh.
    """
    title_area = _normalize_text(text[:350])

    for statement_type, headings in STATEMENT_HEADINGS.items():
        if any(heading in title_area for heading in headings):
            return statement_type

    return None


def detect_financial_statement_pages(
    pages: list[dict[str, Any]],
) -> dict[str, list[int]]:
    """
    Nhóm trang theo loại báo cáo.

    Trang có tiêu đề xác định loại báo cáo. Các trang tiếp theo
    được xem là trang tiếp nối cho đến báo cáo khác hoặc phần thuyết minh.
    """
    grouped_pages: dict[str, list[int]] = {
        "BALANCE_SHEET": [],
        "INCOME_STATEMENT": [],
        "CASH_FLOW": [],
    }

    active_statement_type: str | None = None

    for page in sorted(pages, key=lambda item: int(item["page_number"])):
        page_number = int(page["page_number"])
        page_text = str(page.get("text", ""))
        normalized_text = _normalize_text(page_text)

        # Phần thuyết minh kết thúc nhóm các báo cáo tài chính chính.
        if any(heading in normalized_text for heading in NOTES_HEADINGS):
            active_statement_type = None
            continue

        # Gặp tiêu đề báo cáo mới thì bắt đầu một nhóm mới.
        detected_type = _find_statement_type(page_text)
        if detected_type is not None:
            active_statement_type = detected_type

        # Các trang kế tiếp tiếp tục thuộc nhóm đang đọc.
        if active_statement_type is not None:
            grouped_pages[active_statement_type].append(page_number)

    return {
        statement_type: page_numbers
        for statement_type, page_numbers in grouped_pages.items()
        if page_numbers
    }