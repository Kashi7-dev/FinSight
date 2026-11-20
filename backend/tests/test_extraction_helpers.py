from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from app.services.llm_extraction_service import (
    _deduplicate_continuation_items,
)
from app.services.statement_page_detector import (
    detect_financial_statement_pages,
)


def make_item(
    *,
    item_code: str,
    raw_label: str,
    source_page: int,
    raw_value_text: str,
    value: Decimal,
):
    """Tạo khoản mục giả để kiểm tra hàm lọc trùng."""
    return SimpleNamespace(
        statement_type="INCOME_STATEMENT",
        item_code=item_code,
        raw_label=raw_label,
        source_page=source_page,
        period_end=date(2024, 12, 31),
        raw_value_text=raw_value_text,
        value=value,
        unit="VND",
        value_status="PRESENT",
    )


def test_detector_groups_statement_pages_and_stops_at_notes():
    pages = [
        {"page_number": 14, "text": "Báo cáo lưu chuyển tiền tệ (tiếp theo)"},
        {"page_number": 7, "text": "Bảng cân đối kế toán hợp nhất"},
        {"page_number": 8, "text": "Bảng cân đối kế toán hợp nhất (tiếp theo)"},
        {
            "page_number": 11,
            "text": "Báo cáo kết quả hoạt động kinh doanh hợp nhất",
        },
        {
            "page_number": 12,
            "text": "Báo cáo kết quả hoạt động kinh doanh (tiếp theo)",
        },
        {
            "page_number": 13,
            "text": "Báo cáo lưu chuyển tiền tệ hợp nhất",
        },
        {"page_number": 15, "text": "Thuyết minh báo cáo tài chính"},
        {"page_number": 16, "text": "Nội dung thuyết minh tiếp theo"},
    ]

    result = detect_financial_statement_pages(pages)

    assert result == {
        "BALANCE_SHEET": [7, 8],
        "INCOME_STATEMENT": [11, 12],
        "CASH_FLOW": [13, 14],
    }


def test_deduplicates_same_item_repeated_on_adjacent_pages():
    first_page_copy = make_item(
        item_code="60",
        raw_label="Lợi nhuận sau thuế TNDN (mang sang trang sau)",
        source_page=11,
        raw_value_text="12.020.023.621.271",
        value=Decimal("12020023621271"),
    )
    next_page_copy = make_item(
        item_code="60",
        raw_label="Lợi nhuận sau thuế TNDN (mang từ trang trước sang)",
        source_page=12,
        raw_value_text="12.020.023.621.271",
        value=Decimal("12020023621271"),
    )

    items, removed_count = _deduplicate_continuation_items(
        [first_page_copy, next_page_copy]
    )

    assert removed_count == 1
    assert len(items) == 1
    assert items[0].source_page == 11


def test_keeps_different_labels_even_when_item_code_is_the_same():
    item_a = make_item(
        item_code="02",
        raw_label="Khấu hao và phân bổ",
        source_page=13,
        raw_value_text="6.915.671.331.197",
        value=Decimal("6915671331197"),
    )
    item_b = make_item(
        item_code="02",
        raw_label="Phân bổ lợi thế thương mại",
        source_page=13,
        raw_value_text="12.295.891.969",
        value=Decimal("12295891969"),
    )

    items, removed_count = _deduplicate_continuation_items([item_a, item_b])

    assert removed_count == 0
    assert len(items) == 2


def test_keeps_continuation_rows_when_values_differ():
    first_page_copy = make_item(
        item_code="60",
        raw_label="Lợi nhuận sau thuế TNDN (mang sang trang sau)",
        source_page=11,
        raw_value_text="12.020.023.621.271",
        value=Decimal("12020023621271"),
    )
    next_page_copy = make_item(
        item_code="60",
        raw_label="Lợi nhuận sau thuế TNDN (mang từ trang trước sang)",
        source_page=12,
        raw_value_text="12.000.000.000.000",
        value=Decimal("12000000000000"),
    )

    items, removed_count = _deduplicate_continuation_items(
        [first_page_copy, next_page_copy]
    )

    assert removed_count == 0
    assert len(items) == 2