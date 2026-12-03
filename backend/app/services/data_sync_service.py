from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID
import tempfile
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models.company_profile import CompanyProfile
from app.models.data_quality_issue import DataQualityIssue
from app.models.data_source import DataSource
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.sync_run import SyncRun
from app.services.data_source_adapter import (
    FinancialDataSourceAdapter,
    FetchedFinancialReport,
)
from app.services.file_storage import (
    SHARED_STORAGE_DIR,
    save_shared_pdf,
)
from app.services.pdf_quality_service import (
    PdfQualityResult,
    inspect_financial_pdf,
)


@dataclass(frozen=True)
class SyncOutcome:
    sync_run_id: UUID
    status: str
    report_ids: tuple[UUID, ...]


def _validate_fetched_report(
    fetched: FetchedFinancialReport,
    company: CompanyProfile,
    source: DataSource,
    fiscal_year: int,
) -> None:
    if fetched.source_code != source.source_code:
        raise ValueError("Report source_code does not match DataSource.")

    if company.ticker_symbol is None:
        raise ValueError("The shared company has no ticker symbol.")

    if fetched.ticker_symbol.strip().casefold() != (
        company.ticker_symbol.strip().casefold()
    ):
        raise ValueError("Report ticker does not match the company.")

    if fetched.fiscal_year != fiscal_year:
        raise ValueError("Report fiscal year does not match the request.")

    if fetched.statement_scope != "CONSOLIDATED":
        raise ValueError("Only consolidated reports are supported.")

    if len(fetched.currency.strip()) != 3:
        raise ValueError("Report currency must be a 3-letter code.")

    if not fetched.source_url.startswith(("https://", "http://")):
        raise ValueError("Report source_url must use HTTP or HTTPS.")


def _add_quality_issue(
    db: Session,
    *,
    sync_run_id: UUID,
    issue_code: str,
    severity: str,
    description: str,
) -> None:
    db.add(
        DataQualityIssue(
            sync_run_id=sync_run_id,
            issue_code=issue_code,
            severity=severity,
            description=description[:4000],
            status="OPEN",
        )
    )
def _inspect_fetched_pdf(
    fetched: FetchedFinancialReport,
    company: CompanyProfile,
) -> PdfQualityResult:
    with tempfile.NamedTemporaryFile(
        suffix=".pdf",
        delete=False,
    ) as temp_file:
        temp_path = Path(temp_file.name)
        temp_file.write(fetched.content)

    period_end = fetched.period_end
    period_markers = (
        period_end.strftime("%d/%m/%Y"),
        period_end.strftime("%d-%m-%Y"),
        period_end.strftime("%Y-%m-%d"),
        (
            f"{period_end.day} thang "
            f"{period_end.month} nam {period_end.year}"
        ),
        (
            f"{period_end.day} thang "
            f"{period_end.month:02d} nam {period_end.year}"
        ),
    )

    try:
        if fetched.fiscal_quarter is not None:
            roman_quarters = {1: "I", 2: "II", 3: "III", 4: "IV"}
            quarter = fetched.fiscal_quarter
            period_markers += (
                f"Quý {quarter} năm {fetched.fiscal_year}",
                f"Quý {roman_quarters[quarter]} năm {fetched.fiscal_year}",
            )
        elif fetched.report_type == "ANNUAL":
            period_markers += (f"Năm {fetched.fiscal_year}",)
        elif fetched.report_type == "INTERIM":
            period_markers += (
                f"6 tháng năm {fetched.fiscal_year}",
                f"Bán niên năm {fetched.fiscal_year}",
            )

        return inspect_financial_pdf(
            temp_path,
            company_markers=(company.name.strip(),),
            period_markers=period_markers,
        )
    finally:
        temp_path.unlink(missing_ok=True)

def sync_company_reports(
    db: Session,
    *,
    company: CompanyProfile,
    source: DataSource,
    adapter: FinancialDataSourceAdapter,
    fiscal_year: int,
) -> SyncOutcome:
    """Fetch PDF reports, store them, and queue extraction jobs."""

    if company.scope != "SHARED":
        raise ValueError("Only shared companies can be synchronized.")

    if not source.is_active:
        raise ValueError("The data source is inactive.")

    if company.ticker_symbol is None:
        raise ValueError("The shared company has no ticker symbol.")

    run = SyncRun(
        data_source_id=source.id,
        status="RUNNING",
        records_fetched=0,
        records_accepted=0,
        records_rejected=0,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    run_id = run.id
    fetched_count = 0
    saved_storage_keys: list[str] = []
    created_report_ids: list[UUID] = []
    duplicate_count = 0

    try:
        fetched_reports = adapter.fetch_reports(
            ticker_symbol=company.ticker_symbol,
            fiscal_year=fiscal_year,
        )
        fetched_count = len(fetched_reports)
        run.records_fetched = fetched_count

        for fetched in fetched_reports:
            try:
                _validate_fetched_report(
                    fetched,
                    company,
                    source,
                    fiscal_year,
                )

                duplicate_id = db.scalar(
                    select(FinancialReport.id).where(
                        FinancialReport.company_profile_id == company.id,
                        FinancialReport.data_source_id == source.id,
                        FinancialReport.source_url == fetched.source_url,
                    )
                )

                if duplicate_id is not None:
                    duplicate_count += 1
                    run.records_rejected += 1
                    _add_quality_issue(
                        db,
                        sync_run_id=run_id,
                        issue_code="DUPLICATE_EXTERNAL_REPORT",
                        severity="LOW",
                        description=(
                            f"Report already exists at {fetched.source_url}"
                        ),
                    )
                    continue
                quality = _inspect_fetched_pdf(fetched, company)

                if not quality.accepted:
                    run.records_rejected += 1
                    _add_quality_issue(
                        db,
                        sync_run_id=run_id,
                        issue_code="PDF_QUALITY_GATE_FAILED",
                        severity="HIGH",
                        description=(
                            f"PDF không đạt kiểm định. "
                            f"Mode={quality.extraction_mode}; "
                            f"pages={quality.page_count}; "
                            f"readable_pages={quality.readable_pages}. "
                            f"Issues: {'; '.join(quality.issues)}"
                        ),
                    )
                    continue

                storage_key, original_filename = save_shared_pdf(
                    fetched.content,
                    fetched.original_filename,
                )
                saved_storage_keys.append(storage_key)

                report = FinancialReport(
                    company_profile_id=company.id,
                    uploaded_by_user_id=None,
                    data_source_id=source.id,
                    origin="EXTERNAL",
                    report_type=fetched.report_type,
                    statement_scope=fetched.statement_scope,
                    fiscal_year=fetched.fiscal_year,
                    fiscal_quarter=fetched.fiscal_quarter,
                    period_start=fetched.period_start,
                    period_end=fetched.period_end,
                    currency=fetched.currency.upper(),
                    original_filename=original_filename,
                    storage_key=storage_key,
                    source_url=fetched.source_url,
                    status="UPLOADED",
                )
                db.add(report)
                db.flush()

                db.add(
                    ExtractionJob(
                        report_id=report.id,
                        status="QUEUED",
                        attempt_number=1,
                    )
                )

                created_report_ids.append(report.id)
                run.records_accepted += 1

            except ValueError as exc:
                run.records_rejected += 1
                _add_quality_issue(
                    db,
                    sync_run_id=run_id,
                    issue_code="INVALID_EXTERNAL_REPORT",
                    severity="HIGH",
                    description=str(exc),
                )

        if run.records_rejected > duplicate_count:
            run.status = (
                "PARTIAL"
                if run.records_accepted
                else "FAILED"
            )
        else:
            run.status = "COMPLETED"

        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(run)

        return SyncOutcome(
            sync_run_id=run.id,
            status=run.status,
            report_ids=tuple(created_report_ids),
        )

    except Exception as exc:
        db.rollback()

        # If saving succeeded but the database transaction failed,
        # remove the newly written files to avoid orphan PDFs.
        for storage_key in saved_storage_keys:
            filename = Path(storage_key).name
            try:
                (SHARED_STORAGE_DIR / filename).unlink(missing_ok=True)
            except OSError:
                pass

        failed_run = db.get(SyncRun, run_id)
        failed_run.status = "FAILED"
        failed_run.records_fetched = fetched_count
        failed_run.records_accepted = 0
        failed_run.records_rejected = fetched_count
        failed_run.error_message = str(exc)[:2000]
        failed_run.finished_at = datetime.now(timezone.utc)

        _add_quality_issue(
            db,
            sync_run_id=run_id,
            issue_code="SYNC_RUN_FAILED",
            severity="HIGH",
            description=str(exc),
        )
        db.commit()
        db.refresh(failed_run)

        return SyncOutcome(
            sync_run_id=failed_run.id,
            status=failed_run.status,
            report_ids=(),
        )