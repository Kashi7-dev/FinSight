"""Read unambiguous monetary rows from standard Vietnamese statements."""

import calendar
import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from pypdf import PdfReader

from app.schemas.llm_extraction import FinancialExtractionResult, FinancialItemCandidate
from app.services.ocr_service import _ocr_missing_pages
from app.services.statement_item_normalizer import _normalize_label
from app.services.statement_page_detector import _normalize_text


# A code only identifies a row when the printed label also agrees with it.
ROWS = {
    "BALANCE_SHEET": {
        "100": ("CURRENT_ASSETS", ("tai san ngan han", "current assets")),
        "110": ("CASH_EQUIVALENTS", ("tien va cac khoan tuong duong tien", "cash and cash equivalents")),
        "120": ("SHORT_TERM_INVESTMENTS", ("dau tu tai chinh ngan han", "short term investments")),
        "130": ("SHORT_TERM_RECEIVABLES", ("cac khoan phai thu ngan han", "short term receivables")),
        "140": ("INVENTORY", ("hang ton kho", "inventories", "inventory")),
        "270": ("TOTAL_ASSETS", ("tong cong tai san", "tong tai san", "total assets")),
        "300": ("TOTAL_LIABILITIES", ("no phai tra", "total liabilities")),
        "310": ("CURRENT_LIABILITIES", ("no ngan han", "no phai tra ngan han", "current liabilities")),
        "400": ("TOTAL_EQUITY", ("von chu so huu", "total equity")),
    },
    "INCOME_STATEMENT": {
        "10": ("NET_REVENUE", ("doanh thu thuan", "net revenue")),
        "11": ("COST_OF_GOODS_SOLD", ("gia von hang ban", "cost of goods sold")),
        "20": ("GROSS_PROFIT", ("loi nhuan gop", "gross profit")),
        "23": ("INTEREST_EXPENSE", ("chi phi lai vay", "interest expense")),
        "30": ("OPERATING_INCOME", ("loi nhuan thuan tu hoat dong", "operating income")),
        "50": ("PROFIT_BEFORE_TAX", ("loi nhuan ke toan truoc thue", "profit before tax")),
        "60": ("CONSOLIDATED_NET_INCOME", ("loi nhuan sau thue thu nhap", "loi nhuan sau thue tndn", "profit after tax")),
    },
    "CASH_FLOW": {
        "20": ("OPERATING_CASH_FLOW", ("luu chuyen tien thuan tu hoat dong kinh", "net cash flows from operating")),
        "21": ("CAPITAL_EXPENDITURE", ("tien chi de mua sam xay dung", "tien chi mua sam xay dung tai san", "purchase of fixed assets", "capital expenditure")),
    },
}

DATE = re.compile(r"(?<!\d)(\d{1,2})\s*[/.-]\s*(\d{1,2})\s*[/.-]\s*(\d{4})(?!\d)")
VI_DATE = re.compile(r"(?<!\d)(\d{1,2})\s+thang\s+(\d{1,2})\s+nam\s+(\d{4})(?!\d)")
LABEL_CODE = re.compile(r"(?P<label>.+?)\s+(?P<code>\d{2,3})(?:\s+[\d./]{1,6})?\s*$")
GROUPED = r"(?:\d{1,3}(?:\.\s*\d{3})+|\d{1,3}(?:,\s*\d{3})+)"
NUMBER = rf"(?:{GROUPED}|\d{{1,18}})"
VALUE = rf"(?:\(\s*{NUMBER}\s*\)|-{NUMBER}|{NUMBER}|[-–—])"
AMOUNTS = re.compile(
    rf"(?:\s{{2,}}|\s(?=\(?-?{GROUPED}(?![\d.,])))"
    rf"(?P<first>{VALUE})(?:\s{{2,}}|\s(?=\(?-?{GROUPED}(?![\d.,])))"
    rf"(?P<second>{VALUE})(?:\s{{2,}}[^\d]{{1,4}})?\s*$"
)
UNITS = {
    "vnd": "VND", "dong": "VND", "nghin dong": "nghìn VND",
    "ngan dong": "nghìn VND", "trieu dong": "triệu VND",
    "nghin vnd": "nghìn VND", "ngan vnd": "nghìn VND", "trieu vnd": "triệu VND",
}
DECLARED_UNIT = re.compile(r"\b(?:don vi(?: tinh)?|unit)\s*:\s*(trieu vnd|trieu dong|nghin vnd|nghin dong|ngan vnd|ngan dong|vnd|dong)\b")


def _dates(pattern: re.Pattern, text: str) -> list[date]:
    found = []
    for day, month, year in pattern.findall(text):
        try:
            found.append(date(int(year), int(month), int(day)))
        except ValueError:
            continue
    return found


def _previous_year(day: date) -> date:
    year = day.year - 1
    return day.replace(year=year, day=min(day.day, calendar.monthrange(year, day.month)[1]))


def _columns(
    lines: list[str], statement: str, period_end: date, period_start: date | None, annual: bool,
) -> tuple[tuple[date, date], str] | None:
    header = [_normalize_text(line) for line in lines[:22]]
    previous = _previous_year(period_end)
    opening = period_start or previous + timedelta(days=1)
    observed_date = any(period_end in _dates(VI_DATE, line) or period_end in _dates(DATE, line) for line in header)
    for index, line in enumerate(header):
        if not any(marker in line for marker in ("ma", "minh", "chi tieu", "code", "note")):
            continue
        units = DECLARED_UNIT.search(" ".join(header[max(0, index - 6):index + 1]))
        if units:
            unit = UNITS[units.group(1)]
        elif any(re.search(r"\bvnd\s+vnd\b", row) for row in header[index:index + 3]):
            unit = "VND"
        else:
            continue

        dates = _dates(DATE, line)
        if len(dates) == 2 and len(set(dates)) == 2 and period_end in dates:
            if statement == "BALANCE_SHEET" and opening in dates:
                if not annual and period_start is None:
                    continue
                dates = [opening - timedelta(days=1) if day == opening else day for day in dates]
            if max(dates) == period_end:
                return (dates[0], dates[1]), unit
        if not annual or not observed_date:
            continue
        years = re.findall(r"\b(?:19|20)\d{2}\b", line)
        if len(years) == 2 and set(years) == {str(period_end.year), str(previous.year)}:
            year_dates = {str(period_end.year): period_end, str(previous.year): previous}
            return (year_dates[years[0]], year_dates[years[1]]), unit
        labels = ("so cuoi nam", "so dau nam") if statement == "BALANCE_SHEET" else ("nam nay", "nam truoc")
        if all(label in line for label in labels):
            comparison = opening - timedelta(days=1) if statement == "BALANCE_SHEET" else previous
            periods = (period_end, comparison) if line.index(labels[0]) < line.index(labels[1]) else (comparison, period_end)
            return periods, unit
    return None


def _amount(raw: str) -> Decimal | None:
    if raw in ("-", "–", "—"):
        return None
    negative = raw.startswith(("(", "-"))
    numeric = re.sub(r"[().,\s-]", "", raw)
    return Decimal(numeric).copy_negate() if negative else Decimal(numeric)


def _page_candidates(
    text: str, page: int, statement: str, period_end: date,
    period_start: date | None, annual: bool,
) -> list[FinancialItemCandidate]:
    lines = text.replace("\t", "    ").splitlines()
    columns = _columns(lines, statement, period_end, period_start, annual)
    if columns is None:
        return []
    periods, unit = columns
    candidates = []
    for index, line in enumerate(lines):
        amounts = AMOUNTS.search(line)
        if amounts is None:
            continue
        metadata = LABEL_CODE.fullmatch(line[:amounts.start()].rstrip())
        if metadata is None:
            continue
        code = metadata["code"]
        rule = ROWS[statement].get(code)
        if rule is None:
            continue
        normalized_code, aliases = rule
        raw_label = metadata["label"].strip(" |;:_,!‘'`~")
        folded = _normalize_label(raw_label)
        compact = folded.replace(" ", "")
        if not any(alias.replace(" ", "") in compact for alias in aliases):
            if index == 0 or AMOUNTS.search(lines[index - 1]):
                continue
            previous = lines[index - 1].strip(" |;:_,!‘'`~")
            if not previous or len(previous) > 120 or not any(
                alias in _normalize_label(previous) for alias in aliases
            ):
                continue
            raw_label = f"{previous} {raw_label}".strip()
        if not raw_label or len(raw_label) > 500:
            continue
        raw_values = (amounts["first"], amounts["second"])
        values = tuple(_amount(raw) for raw in raw_values)
        if any(value is not None and abs(value) >= Decimal("1e18") for value in values):
            continue
        for period, raw, value in zip(periods, raw_values, values, strict=True):
            candidates.append(FinancialItemCandidate(
                statement_type=statement, period_end=period, item_code=code,
                raw_label=raw_label, normalized_code=normalized_code,
                raw_value_text=raw, value=value, unit=unit,
                value_status="PRESENT" if value is not None else "MISSING",
                source_page=page, evidence=line.strip(), confidence=None,
            ))
    return candidates


def extract_local_statement_items(
    pdf_path: Path, pages: list[dict], statement_pages: dict[str, list[int]], *,
    period_end: date | None, period_start: date | None, report_type: str, currency: str,
) -> FinancialExtractionResult:
    if period_end is None or currency.upper() != "VND":
        return FinancialExtractionResult(items=[])
    source = {int(page["page_number"]): page for page in pages}
    indexes = sorted({number - 1 for numbers in statement_pages.values() for number in numbers if number in source})
    scans = [index for index in indexes if source[index + 1].get("extraction_method") == "OCR"]
    layout_text = _ocr_missing_pages(pdf_path, scans, preserve_layout=True)
    native = [index for index in indexes if index not in layout_text]
    if native:
        reader = PdfReader(pdf_path)
        for index in native:
            layout_text[index] = reader.pages[index].extract_text(extraction_mode="layout") or ""

    kept = {}
    conflicts = set()
    for statement, numbers in statement_pages.items():
        for number in numbers:
            for item in _page_candidates(
                layout_text.get(number - 1, ""), number, statement, period_end,
                period_start, report_type == "ANNUAL",
            ):
                key = (statement, item.item_code, item.period_end)
                previous = kept.setdefault(key, item)
                if (previous.value, previous.unit) != (item.value, item.unit):
                    conflicts.add(key)
    return FinancialExtractionResult(items=[item for key, item in kept.items() if key not in conflicts])
