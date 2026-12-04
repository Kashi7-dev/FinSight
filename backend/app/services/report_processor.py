import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter, sleep
from uuid import UUID

from sqlalchemy import delete, select

from app.db.session import SessionLocal
from app.models.citation import Citation
from app.models.document_chunk import DocumentChunk
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.statement_item import StatementItem
from app.schemas.llm_extraction import FinancialExtractionResult
from app.services.llm_extraction_service import (
    GeminiExtractionError,
    GeminiExtractionFormatError,
    extract_financial_items_from_pdf,
)
from app.services.local_statement_extraction import extract_local_statement_items
from app.services.ocr_service import PdfExtractionError, extract_pdf_pages_with_ocr
from app.services.statement_page_detector import (
    detect_financial_statement_pages,
)
from app.services.statement_item_normalizer import (
    normalize_financial_item_code,
    resolve_approved_item_code,
)


logger = logging.getLogger("uvicorn.error")

# report_processor.py nằm trong backend/app/services/,
# nên parents[2] trỏ tới thư mục backend.
BACKEND_DIR = Path(__file__).resolve().parents[2]
PRIVATE_REPORTS_DIR = BACKEND_DIR / "storage" / "private_reports"

CHUNK_SIZE = 2500
CHUNK_OVERLAP = 200


def _resolve_pdf_path(storage_key: str) -> Path:
    """Tìm đường dẫn PDF trên ổ đĩa từ storage_key trong database."""
    key_path = Path(storage_key)

    # Một số cách lưu trữ có thể giữ đường dẫn tuyệt đối.
    if key_path.is_absolute() and key_path.is_file():
        return key_path

    # Thử storage_key như một đường dẫn tương đối từ backend.
    backend_candidate = BACKEND_DIR / key_path
    if backend_candidate.is_file():
        return backend_candidate

    # Trường hợp storage_key chỉ là tên file.
    private_candidate = PRIVATE_REPORTS_DIR / key_path.name
    if private_candidate.is_file():
        return private_candidate

    # Trả vị trí dự kiến để lỗi FileNotFoundError chỉ rõ đường dẫn.
    return private_candidate


def _split_text(
    text: str,
    chunk_size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> list[str]:
    """Chia văn bản dài thành các đoạn có phần chồng lặp nhỏ."""
    cleaned_text = text.strip()
    if not cleaned_text:
        return []

    chunks: list[str] = []
    start = 0
    text_length = len(cleaned_text)

    while start < text_length:
        end = min(start + chunk_size, text_length)

        # Cố gắng cắt ở cuối dòng để hạn chế cắt giữa khoản mục.
        if end < text_length:
            newline_position = cleaned_text.rfind("\n", start, end)
            if newline_position > start:
                end = newline_position

        chunk = cleaned_text[start:end].strip()
        if chunk:
            chunks.append(chunk)

        if end >= text_length:
            break

        # Phần overlap giúp giữ ngữ cảnh giữa hai chunk liền kề.
        start = max(end - overlap, start + 1)

    return chunks


def _extract_statement_groups(
    pdf_path: Path,
    statement_pages: dict[str, list[int]],
) -> FinancialExtractionResult:
    """Retry a transient extraction failure once for the affected statement."""
    results = []
    for statement_type, pages in statement_pages.items():
        if not pages:
            continue

        try:
            result = extract_financial_items_from_pdf(
                pdf_path, pages, expected_statement_type=statement_type
            )
        except GeminiExtractionError as exc:
            if exc.status_code != 503 and not isinstance(exc, GeminiExtractionFormatError):
                raise

            delay = max(30, exc.retry_after or 0)
            logger.warning(
                "Retrying Gemini extraction: statement=%s, pages=%s, delay=%ss, reason=%s",
                statement_type, pages, delay, exc,
            )
            sleep(delay)
            result = extract_financial_items_from_pdf(
                pdf_path, pages, expected_statement_type=statement_type
            )
        results.append(result)

    return FinancialExtractionResult(
        items=[item for result in results for item in result.items],
        warnings=[warning for result in results for warning in result.warnings],
    )


def process_pdf_report(report_id: UUID, *, raise_gemini_error: bool = False) -> None:
    """OCR PDF, tìm trang báo cáo, trích xuất khoản mục và lưu để rà soát."""
    db = SessionLocal()

    try:
        # Tìm job đang chờ xử lý mới nhất của báo cáo này.
        job = db.scalar(
            select(ExtractionJob)
            .where(
                ExtractionJob.report_id == report_id,
                ExtractionJob.status.in_(("QUEUED", "PROCESSING")),
            )
            .order_by(ExtractionJob.attempt_number.desc(), ExtractionJob.created_at.desc())
            .limit(1)
        )

        if job is None:
            logger.warning(
                "No queued extraction job found for report_id=%s",
                report_id,
            )
            return

        report = db.get(FinancialReport, report_id)
        if report is None:
            job.status = "FAILED"
            job.error_message = "Financial report was not found."
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
            return

        if not report.storage_key:
            job.status = "FAILED"
            job.error_message = "The report has no storage key."
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
            return

        report.status = "PROCESSING"
        job.status = "PROCESSING"
        job.started_at = datetime.now(timezone.utc)
        job.error_message = None
        db.commit()

        pdf_path = _resolve_pdf_path(report.storage_key)
        if not pdf_path.is_file():
            raise PdfExtractionError("Không tìm thấy tệp PDF đã tải lên. Hãy tải lại tệp nguồn.")

        # Đọc lớp chữ có sẵn; OCR scan được chia luồng và chạy song song.
        ocr_started = perf_counter()
        pages = extract_pdf_pages_with_ocr(pdf_path)
        ocr_elapsed = perf_counter() - ocr_started
        ocr_page_count = sum(
            page.get("extraction_method") == "OCR" for page in pages
        )
        pages_with_text = [
            page
            for page in pages
            if str(page.get("text", "")).strip()
        ]
        logger.info(
            "PDF text extraction completed: report_id=%s, pages=%s, "
            "ocr_pages=%s, readable_pages=%s, elapsed_seconds=%.2f",
            report_id, len(pages), ocr_page_count, len(pages_with_text),
            ocr_elapsed,
        )

        if not pages_with_text:
            raise PdfExtractionError("OCR không đọc được chữ trong PDF. Hãy kiểm tra chất lượng bản scan.")

        # Xóa trích dẫn gắn với chunk cũ trước để lần xử lý lại không vướng FK.
        old_chunk_ids = select(DocumentChunk.id).where(
            DocumentChunk.report_id == report.id
        )
        db.execute(
            delete(Citation).where(Citation.document_chunk_id.in_(old_chunk_ids))
        )

        # Xóa các chunk cũ để tránh lặp khi OCR lại cùng báo cáo.
        db.execute(
            delete(DocumentChunk).where(
                DocumentChunk.report_id == report.id
            )
        )

        chunk_index = 0

        for page_data in pages_with_text:
            page_number = int(page_data["page_number"])
            page_text = str(page_data["text"])

            for chunk_text in _split_text(page_text):
                db.add(
                    DocumentChunk(
                        report_id=report.id,
                        chunk_index=chunk_index,
                        page_start=page_number,
                        page_end=page_number,
                        content=chunk_text,
                    )
                )
                chunk_index += 1

        # Nhận diện loại báo cáo và gom các trang thuộc cùng một báo cáo.
        statement_pages = detect_financial_statement_pages(pages_with_text)

        # Gộp nhóm trang thành một danh sách duy nhất, giữ số trang PDF gốc.
        source_pages = sorted(
            {
                page_number
                for page_numbers in statement_pages.values()
                for page_number in page_numbers
            }
        )

        logger.info(
            "Financial statement pages detected: "
            "report_id=%s, pages=%s",
            report_id,
            statement_pages,
        )

        # Lưu OCR trước khi gọi dịch vụ bên ngoài.
        db.commit()

        if not source_pages:
            raise PdfExtractionError("Đã đọc được chữ nhưng chưa tìm thấy trang bảng báo cáo tài chính.")

        # Gửi từng nhóm trang để giảm kích thước mỗi yêu cầu và tránh dồn lượt gọi.
        llm_started = perf_counter()
        local_mode = os.getenv("FINSIGHT_PDF_EXTRACTION_MODE", "auto").strip().lower()
        local_result = FinancialExtractionResult(items=[])
        if local_mode != "gemini":
            try:
                local_result = extract_local_statement_items(
                    pdf_path, pages_with_text, statement_pages, period_end=report.period_end,
                    period_start=report.period_start, report_type=report.report_type, currency=report.currency,
                )
            except Exception as exc:
                logger.warning("Local statement reader unavailable for report_id=%s (%s)", report_id, type(exc).__name__)
        current_local = [
            item for item in local_result.items
            if item.period_end == report.period_end and item.value_status == "PRESENT"
        ]
        local_codes = {item.normalized_code for item in current_local}
        local_has_core_rows = {
            "NET_REVENUE", "CONSOLIDATED_NET_INCOME", "TOTAL_ASSETS", "TOTAL_LIABILITIES",
            "TOTAL_EQUITY", "OPERATING_CASH_FLOW",
        }.issubset(local_codes)
        used_local = False
        review_notice = None
        if local_mode == "local" or local_has_core_rows:
            extraction_result = local_result
            used_local = True
        else:
            try:
                extraction_result = _extract_statement_groups(pdf_path, statement_pages)
            except GeminiExtractionError as exc:
                if not current_local:
                    raise
                logger.warning("Gemini extraction unavailable for report_id=%s: %s", report_id, exc)
                extraction_result = local_result
                used_local = True
            if not extraction_result.items and current_local:
                extraction_result = local_result
                used_local = True
        if used_local:
            review_notice = (
                "FinSight đã đọc các khoản mục chuẩn trên PDF. "
                "Hãy đối chiếu số liệu với tệp gốc và bổ sung các khoản mục còn thiếu trước khi tính chỉ số."
            )
        logger.info(
            "Financial statement extraction completed: report_id=%s, method=%s, statements=%s, "
            "source_pages=%s, items=%s, elapsed_seconds=%.2f",
            report_id, "local" if used_local else "gemini", len(statement_pages), len(source_pages),
            len(extraction_result.items), perf_counter() - llm_started,
        )

        if not extraction_result.items or (used_local and not current_local):
            raise PdfExtractionError(
                "Đã tìm thấy các trang báo cáo nhưng chưa đọc được khoản mục có đủ mã dòng, kỳ và số tiền."
            )

        # Khi Gemini đã trả kết quả thành công, thay các ứng viên cũ
        # chưa duyệt của báo cáo bằng kết quả mới.
        db.execute(
            delete(StatementItem).where(
                StatementItem.report_id == report.id,
                StatementItem.review_status == "PENDING_REVIEW",
            )
        )

        for item in extraction_result.items:
            db.add(
                StatementItem(
                    report_id=report.id,
                    statement_type=item.statement_type,
                    period_end=item.period_end,
                    item_code=item.item_code,
                    normalized_code=(
                        item.normalized_code if used_local else resolve_approved_item_code(
                            normalize_financial_item_code(item.raw_label), item.raw_label,
                            item.statement_type, item.item_code,
                        )
                    ),
                    raw_label=item.raw_label,
                    raw_value_text=item.raw_value_text,
                    value=item.value,
                    unit=item.unit,
                    value_status=item.value_status,
                    source_page=item.source_page,
                    extraction_confidence=item.confidence,
                    review_status="PENDING_REVIEW",
                )
            )

        report.status = "REVIEW_REQUIRED"
        job.status = "REVIEW_REQUIRED"
        job.error_message = review_notice
        job.finished_at = datetime.now(timezone.utc)
        db.commit()

        if extraction_result.warnings:
            logger.warning(
                "Financial extraction returned warnings: "
                "report_id=%s, warning_count=%s",
                report_id,
                len(extraction_result.warnings),
            )

        logger.info(
            "Financial extraction completed: "
            "report_id=%s, chunks=%s, items=%s",
            report_id,
            chunk_index,
            len(extraction_result.items),
        )

    except Exception as exc:
        db.rollback()
        if isinstance(exc, (PdfExtractionError, GeminiExtractionError)):
            logger.warning("PDF processing stopped for report_id=%s: %s", report_id, exc)
        else:
            logger.exception("PDF processing failed for report_id=%s", report_id)

        # Ghi trạng thái lỗi sau khi rollback transaction hiện tại.
        try:
            failed_job = db.scalar(
                select(ExtractionJob)
                .where(ExtractionJob.report_id == report_id)
                .order_by(ExtractionJob.attempt_number.desc(), ExtractionJob.created_at.desc())
                .limit(1)
            )

            if failed_job and failed_job.status in {"QUEUED", "PROCESSING"}:
                failed_report = db.get(FinancialReport, report_id)
                if failed_report is not None:
                    failed_report.status = "FAILED"
                failed_job.status = "FAILED"
                failed_job.error_message = (
                    str(exc) if isinstance(exc, (PdfExtractionError, GeminiExtractionError))
                    else f"Trích xuất báo cáo thất bại ({type(exc).__name__})."
                )
                failed_job.finished_at = datetime.now(timezone.utc)
                db.commit()
        except Exception:
            db.rollback()
            logger.exception(
                "Could not save failed status for report_id=%s",
                report_id,
            )

        if raise_gemini_error and isinstance(exc, (PdfExtractionError, GeminiExtractionError)):
            raise

    finally:
        db.close()
