import pytest

from app.services.statement_item_normalizer import (
    normalize_financial_item_code,
)


@pytest.mark.parametrize(
    ("label", "expected_code"),
    [
        ("Tài sản ngắn hạn", "CURRENT_ASSETS"),
        (
            "A. TÀI SẢN NGẮN HẠN (100 = 110 + 120)",
            "CURRENT_ASSETS",
        ),
        (
            "Tiền và các khoản tương đương tiền",
            "CASH_EQUIVALENTS",
        ),
        ("Doanh thu thuần", "NET_REVENUE"),
        ("Gross profit", "GROSS_PROFIT"),
        ("Nhãn chưa có trong danh sách", None),
    ],
)
def test_normalize_financial_item_code(label, expected_code):
    assert normalize_financial_item_code(label) == expected_code