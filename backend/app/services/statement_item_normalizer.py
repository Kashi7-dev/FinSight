import re
import unicodedata


_LABEL_TO_CODE = {
    "hang ton kho": "INVENTORY",
    "inventory": "INVENTORY",
    "gia von hang ban": "COST_OF_GOODS_SOLD",
    "cost of goods sold": "COST_OF_GOODS_SOLD",
    "loi nhuan thuan tu hoat dong kinh doanh": "OPERATING_INCOME",
    "operating income": "OPERATING_INCOME",
    "chi phi lai vay": "INTEREST_EXPENSE",
    "interest expense": "INTEREST_EXPENSE",
    "tong loi nhuan ke toan truoc thue": "PROFIT_BEFORE_TAX",
    "profit before tax": "PROFIT_BEFORE_TAX",
    "luu chuyen tien thuan tu hoat dong kinh doanh": "OPERATING_CASH_FLOW",
    "net cash flows from operating activities": "OPERATING_CASH_FLOW",
    "tien chi de mua sam xay dung tscd va cac tai san dai han khac": "CAPITAL_EXPENDITURE",
    "capital expenditure": "CAPITAL_EXPENDITURE",

    # Balance sheet
    "tai san ngan han": "CURRENT_ASSETS",
    "tai san luu dong": "CURRENT_ASSETS",
    "current assets": "CURRENT_ASSETS",

    "no ngan han": "CURRENT_LIABILITIES",
    "no phai tra ngan han": "CURRENT_LIABILITIES",
    "current liabilities": "CURRENT_LIABILITIES",

    "tien va cac khoan tuong duong tien": "CASH_EQUIVALENTS",
    "tien va tuong duong tien": "CASH_EQUIVALENTS",
    "cash and cash equivalents": "CASH_EQUIVALENTS",

    "dau tu tai chinh ngan han": "SHORT_TERM_INVESTMENTS",
    "cac khoan dau tu tai chinh ngan han": "SHORT_TERM_INVESTMENTS",
    "short term investments": "SHORT_TERM_INVESTMENTS",

    "cac khoan phai thu ngan han": "SHORT_TERM_RECEIVABLES",
    "phai thu ngan han": "SHORT_TERM_RECEIVABLES",
    "short term receivables": "SHORT_TERM_RECEIVABLES",

    "no phai tra": "TOTAL_LIABILITIES",
    "total liabilities": "TOTAL_LIABILITIES",

    "tong tai san": "TOTAL_ASSETS",
    "tong cong tai san": "TOTAL_ASSETS",
    "total assets": "TOTAL_ASSETS",

    "von chu so huu": "TOTAL_EQUITY",
    "tong von chu so huu": "TOTAL_EQUITY",
    "total equity": "TOTAL_EQUITY",

    # Income statement
    "loi nhuan gop": "GROSS_PROFIT",
    "loi nhuan gop ve ban hang va cung cap dich vu": "GROSS_PROFIT",
    "gross profit": "GROSS_PROFIT",

    "doanh thu thuan": "NET_REVENUE",
    "doanh thu thuan ve ban hang va cung cap dich vu": "NET_REVENUE",
    "net revenue": "NET_REVENUE",

    "loi nhuan sau thue thu nhap doanh nghiep": (
        "CONSOLIDATED_NET_INCOME"
    ),
    "consolidated profit after tax": "CONSOLIDATED_NET_INCOME",
}


def _normalize_label(label: str) -> str:
    label = label.strip().casefold()
    label = label.replace("đ", "d")

    # Bỏ tiền tố đánh mục như "A." và phần giải thích trong ngoặc.
    label = re.sub(r"^\s*[a-z]\s*\.\s*", "", label)
    label = re.sub(r"\([^)]*\)", " ", label)

    # Bỏ dấu tiếng Việt để các cách viết có/không dấu cùng khớp.
    label = unicodedata.normalize("NFD", label)
    label = "".join(
        char
        for char in label
        if unicodedata.category(char) != "Mn"
    )

    label = re.sub(r"[^a-z0-9]+", " ", label)
    return " ".join(label.split())


def normalize_financial_item_code(raw_label: str) -> str | None:
    """Trả mã chuẩn khi nhãn khớp chính xác với một bí danh đã biết."""

    return _LABEL_TO_CODE.get(_normalize_label(raw_label))


def resolve_approved_item_code(
    normalized_code: str | None, raw_label: str, statement_type: str, item_code: str | None,
) -> str | None:
    """Recognize the legacy abbreviated total only with the matching form and row."""
    if normalized_code:
        return normalized_code
    if (
        statement_type == "INCOME_STATEMENT"
        and (item_code or "").strip() == "60"
        and _normalize_label(raw_label) == "loi nhuan sau thue tndn"
    ):
        return "CONSOLIDATED_NET_INCOME"
    return None
