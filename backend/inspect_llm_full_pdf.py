from uuid import UUID

from dotenv import load_dotenv

from app.db.session import SessionLocal
from app.models.financial_report import FinancialReport
from app.services.llm_extraction_service import (
    extract_financial_items_from_pdf,
)
from app.services.report_processor import _resolve_pdf_path


load_dotenv()

REPORT_ID = UUID("29a0ca04-efae-4560-ae70-8c2330501194")

db = SessionLocal()

try:
    report = db.get(FinancialReport, REPORT_ID)

    if report is None:
        raise ValueError(f"Report not found: {REPORT_ID}")

    if not report.storage_key:
        raise ValueError("The report has no stored PDF path.")

    pdf_path = _resolve_pdf_path(report.storage_key)
    source_pages = [7, 8, 9, 10, 11, 12, 13, 14]
    result = extract_financial_items_from_pdf(pdf_path, source_pages)

    print(result.model_dump_json(indent=2))

finally:
    db.close()