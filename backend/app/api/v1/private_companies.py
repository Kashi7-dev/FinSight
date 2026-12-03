from csv import Error as CsvError
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.db.dependencies import get_db
from app.models.chat_message import ChatMessage
from app.models.chat_session import ChatSession
from app.models.citation import Citation
from app.models.company_profile import CompanyProfile
from app.models.document_chunk import DocumentChunk
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.forecast_point import ForecastPoint
from app.models.forecast_run import ForecastRun
from app.models.metric_input import MetricInput
from app.models.metric_result import MetricResult
from app.models.metric_run import MetricRun
from app.models.statement_item import StatementItem
from app.models.statement_item_audit import StatementItemAudit
from app.models.user import User
from app.schemas.company import CompanyProfileCreate, CompanySummary, PrivateCompanyUpdate
from app.schemas.financial_report import FinancialReportSummary, ReportProcessingStatus, ReportUploadAccepted
from app.schemas.metric import MetricInputResponse, MetricResultResponse
from app.schemas.statement_item import StatementItemCorrection, StatementItemResponse, StatementItemReviewDecision
from app.services.file_storage import MAX_UPLOAD_BYTES, delete_private_pdf, get_private_pdf_path, save_private_pdf
from app.services.metric_run_service import calculate_and_save_report_metrics
from app.services.background_tasks import enqueue_report_extraction
from app.services.statement_item_audit import item_snapshot, record_item_change
from app.services.tabular_import import ImportedItem, parse_table, statement_fields

router = APIRouter(prefix="/my/companies", tags=["My Companies"])


@router.post(
    "/",
    response_model=CompanySummary,
    status_code=status.HTTP_201_CREATED,
)
def create_private_company(
    payload: CompanyProfileCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CompanySummary:
    company_name = payload.name.strip()

    if not company_name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Company name cannot be blank",
        )

    company = CompanyProfile(
        name=company_name,
        ticker_symbol=payload.ticker_symbol,
        country_code=payload.country_code,
        industry=payload.industry,
        scope="PRIVATE",
        owner_user_id=current_user.id,
    )

    db.add(company)
    db.commit()
    db.refresh(company)

    return company

@router.get(
    "/",
    response_model=list[CompanySummary],
)
def list_my_companies(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CompanySummary]:
    statement = (
        select(CompanyProfile)
        .where(
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
        )
        .order_by(CompanyProfile.name)
    )

    companies = db.scalars(statement).all()
    return list(companies)

@router.get(
    "/{company_id}",
    response_model=CompanySummary,
)
def get_my_company(
    company_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CompanySummary:
    statement = select(CompanyProfile).where(
        CompanyProfile.id == company_id,
        CompanyProfile.owner_user_id == current_user.id,
        CompanyProfile.scope == "PRIVATE",
    )

    company = db.scalar(statement)

    if company is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Company profile not found",
        )

    return company

@router.patch(
    "/{company_id}",
    response_model=CompanySummary,
)
def update_my_company(
    company_id: UUID,
    payload: PrivateCompanyUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CompanySummary:
    company = db.scalar(
        select(CompanyProfile).where(
            CompanyProfile.id == company_id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
        )
    )

    if company is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Company profile not found",
        )

    updates = payload.model_dump(exclude_unset=True)

    if not updates:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide at least one field to update",
        )

    if "name" in updates:
        if updates["name"] is None or not updates["name"].strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Company name cannot be blank",
            )
        updates["name"] = updates["name"].strip()

    if "ticker_symbol" in updates and updates["ticker_symbol"] is not None:
        ticker = updates["ticker_symbol"].strip()
        updates["ticker_symbol"] = ticker or None

    for field, value in updates.items():
        setattr(company, field, value)

    db.commit()
    db.refresh(company)

    return company

@router.get(
    "/{company_id}/reports",
    response_model=list[FinancialReportSummary],
)
def list_my_company_reports(
    company_id: UUID,
    fiscal_year: int | None = None,
    report_type: Literal["ANNUAL", "QUARTERLY", "INTERIM"] | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[FinancialReportSummary]:
    company = db.scalar(
        select(CompanyProfile).where(
            CompanyProfile.id == company_id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
        )
    )

    if company is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Company profile not found",
        )

    statement = (
        select(FinancialReport)
        .where(
            FinancialReport.company_profile_id == company_id,
            FinancialReport.uploaded_by_user_id == current_user.id,
            FinancialReport.origin == "USER_UPLOAD",
        )
        .order_by(FinancialReport.created_at.desc())
    )

    if fiscal_year is not None:
        statement = statement.where(FinancialReport.fiscal_year == fiscal_year)
    if report_type is not None:
        statement = statement.where(FinancialReport.report_type == report_type)
    reports = db.scalars(statement).all()
    return list(reports)

@router.post(
    "/{company_id}/reports",
    response_model=ReportUploadAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_private_report(
    company_id: UUID,
    file: UploadFile = File(...),
    report_type: Literal["ANNUAL", "QUARTERLY", "INTERIM"] = Form(...),
    statement_scope: Literal["CONSOLIDATED", "SEPARATE"] = Form(...),
    fiscal_year: int = Form(..., ge=1900, le=2100),
    currency: str = Form(..., min_length=3, max_length=3),
    presentation_unit: str | None = Form(default=None, max_length=30),
    audit_status: Literal["AUDITED", "UNAUDITED", "REVIEWED", "UNKNOWN"] | None = Form(default=None),
    fiscal_quarter: int | None = Form(default=None, ge=1, le=4),
    period_start: date | None = Form(default=None),
    period_end: date | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReportUploadAccepted:
    company = db.scalar(
        select(CompanyProfile).where(
            CompanyProfile.id == company_id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
        )
    )

    if company is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Company profile not found",
        )

    if period_start and period_end and period_start > period_end:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="period_start cannot be after period_end",
        )

    currency_code = currency.strip().upper()
    if len(currency_code) != 3 or not currency_code.isascii() or not currency_code.isalpha():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="currency must be a three-letter code",
        )

    original_filename = Path((file.filename or "report.pdf").replace("\\", "/")).name[:255]
    extension = Path(original_filename).suffix.lower()
    table = None
    try:
        if extension in {".csv", ".xlsx"}:
            try:
                content = await file.read(MAX_UPLOAD_BYTES + 1)
            finally:
                await file.close()
            if len(content) > MAX_UPLOAD_BYTES:
                raise ValueError("File exceeds the 20 MB limit")
            table = parse_table(content, extension)
            storage_key = f"{uuid4()}{extension}"
            path = get_private_pdf_path(storage_key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        else:
            storage_key, original_filename = await save_private_pdf(file)
    except ImportError as exc:
        raise HTTPException(503, "Excel support requires openpyxl") from exc
    except (ValueError, BadZipFile, KeyError, CsvError, ParseError, IndexError) as exc:
        raise HTTPException(400, "Invalid report file: " + str(exc)) from exc

    report = FinancialReport(
        company_profile_id=company.id,
        uploaded_by_user_id=current_user.id,
        data_source_id=None,
        origin="USER_UPLOAD",
        report_type=report_type,
        statement_scope=statement_scope,
        fiscal_year=fiscal_year,
        fiscal_quarter=fiscal_quarter,
        period_start=period_start,
        period_end=period_end,
        currency=currency_code,
        presentation_unit=presentation_unit,
        audit_status=audit_status,
        original_filename=original_filename,
        storage_key=storage_key,
        status="UPLOADED" if table is None else "REVIEW_REQUIRED",
    )

    try:
        db.execute(select(CompanyProfile.id).where(
            CompanyProfile.id == company.id
        ).with_for_update())
        digest = sha256(get_private_pdf_path(storage_key).read_bytes()).digest()
        existing_keys = db.scalars(select(FinancialReport.storage_key).where(
            FinancialReport.company_profile_id == company.id,
            FinancialReport.storage_key.is_not(None),
        ))
        for key in existing_keys:
            try:
                existing_path = get_private_pdf_path(key)
            except ValueError:
                continue
            if existing_path.is_file() and sha256(existing_path.read_bytes()).digest() == digest:
                raise HTTPException(409, "This report file already exists for the company")

        db.add(report)
        db.flush()

        job = ExtractionJob(
            report_id=report.id,
            status="QUEUED" if table is None else "REVIEW_REQUIRED",
            attempt_number=1,
        )
        if table is not None:
            db.add_all(
                StatementItem(report_id=report.id, **statement_fields(item))
                for _, item in table
            )
            for chunk_index, offset in enumerate(range(0, len(table), 10)):
                excerpt = "\n".join(
                    f"Row {row}: {item.period_end} | {item.raw_label} | "
                    f"{item.value or item.value_status} | {item.unit}"
                    for row, item in table[offset:offset + 10]
                )
                db.add(DocumentChunk(
                    report_id=report.id, chunk_index=chunk_index, content=excerpt,
                    section_title=f"Table rows {table[offset][0]}–{table[min(offset + 9, len(table) - 1)][0]}",
                ))
            job.finished_at = datetime.now(timezone.utc)
        db.add(job)
        if table is None:
            enqueue_report_extraction(db, job)
        db.commit()
    except Exception:
        db.rollback()
        delete_private_pdf(storage_key)
        raise
    return ReportUploadAccepted(
        report_id=report.id,
        extraction_job_id=job.id,
        job_status=job.status,
        message=("Report uploaded and queued for extraction" if table is None else "Report imported and ready for review"),
    )
    
@router.get(
    "/{company_id}/reports/{report_id}",
    response_model=ReportProcessingStatus,
)
def get_my_report_status(
    company_id: UUID,
    report_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReportProcessingStatus:
    report = db.scalar(
        select(FinancialReport)
        .join(
            CompanyProfile,
            CompanyProfile.id == FinancialReport.company_profile_id,
        )
        .where(
            FinancialReport.id == report_id,
            FinancialReport.company_profile_id == company_id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
            FinancialReport.uploaded_by_user_id == current_user.id,
            FinancialReport.origin == "USER_UPLOAD",
        )
    )

    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found",
        )

    job = db.scalar(
        select(ExtractionJob)
        .where(ExtractionJob.report_id == report.id)
        .order_by(ExtractionJob.attempt_number.desc(), ExtractionJob.created_at.desc())
        .limit(1)
    )

    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Extraction job not found",
        )

    return ReportProcessingStatus(
        report_id=report.id,
        original_filename=report.original_filename,
        report_status=report.status,
        extraction_job_id=job.id,
        job_status=job.status,
        error_message=job.error_message,
        job_created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )
    
@router.get(
    "/{company_id}/reports/{report_id}/statement-items",
    response_model=list[StatementItemResponse],
)
def list_my_report_statement_items(
    company_id: UUID,
    report_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[StatementItemResponse]:
    # Trước tiên xác nhận báo cáo thuộc công ty riêng của người dùng.
    report = db.scalar(
        select(FinancialReport)
        .join(
            CompanyProfile,
            CompanyProfile.id == FinancialReport.company_profile_id,
        )
        .where(
            FinancialReport.id == report_id,
            FinancialReport.company_profile_id == company_id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
            FinancialReport.uploaded_by_user_id == current_user.id,
            FinancialReport.origin == "USER_UPLOAD",
        )
    )

    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found",
        )

    statement = (
        select(StatementItem)
        .where(StatementItem.report_id == report.id)
        .order_by(
            StatementItem.statement_type,
            StatementItem.period_end,
            StatementItem.item_code,
            StatementItem.source_page,
        )
    )

    return list(db.scalars(statement).all())

@router.patch(
    "/{company_id}/reports/{report_id}/statement-items/{item_id}",
    response_model=StatementItemResponse,
)
def correct_my_report_statement_item(
    company_id: UUID,
    report_id: UUID,
    item_id: UUID,
    payload: StatementItemCorrection,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StatementItemResponse:
    item = db.scalar(
        select(StatementItem)
        .join(
            FinancialReport,
            FinancialReport.id == StatementItem.report_id,
        )
        .join(
            CompanyProfile,
            CompanyProfile.id == FinancialReport.company_profile_id,
        )
        .where(
            StatementItem.id == item_id,
            StatementItem.report_id == report_id,
            FinancialReport.company_profile_id == company_id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
            FinancialReport.uploaded_by_user_id == current_user.id,
            FinancialReport.origin == "USER_UPLOAD",
        )
        .with_for_update(of=(FinancialReport, StatementItem))
    )

    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Statement item not found",
        )

    if item.review_status != "PENDING_REVIEW":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only pending items can be corrected",
        )

    before = item_snapshot(item)
    corrections = payload.model_dump(exclude_unset=True)

    for field, value in corrections.items():
        if field in {"raw_label", "unit"}:
            value = value.strip()
        setattr(item, field, value)

    record_item_change(db, item, current_user, "CORRECT", before)
    db.commit()
    db.refresh(item)

    return item

@router.post(
    "/{company_id}/reports/{report_id}/statement-items/{item_id}/review",
    response_model=StatementItemResponse,
)
def review_my_report_statement_item(
    company_id: UUID,
    report_id: UUID,
    item_id: UUID,
    payload: StatementItemReviewDecision,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StatementItemResponse:
    item = db.scalar(
        select(StatementItem)
        .join(
            FinancialReport,
            FinancialReport.id == StatementItem.report_id,
        )
        .join(
            CompanyProfile,
            CompanyProfile.id == FinancialReport.company_profile_id,
        )
        .where(
            StatementItem.id == item_id,
            StatementItem.report_id == report_id,
            FinancialReport.company_profile_id == company_id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
            FinancialReport.uploaded_by_user_id == current_user.id,
            FinancialReport.origin == "USER_UPLOAD",
        )
        .with_for_update(of=(FinancialReport, StatementItem))
    )

    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Statement item not found",
        )

    if item.review_status != "PENDING_REVIEW":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only pending items can be reviewed",
        )

    before = item_snapshot(item)
    item.review_status = payload.review_status
    record_item_change(db, item, current_user, "REVIEW", before)
    db.flush()

    pending_item_id = db.scalar(
        select(StatementItem.id)
        .where(
            StatementItem.report_id == report_id,
            StatementItem.review_status == "PENDING_REVIEW",
        )
        .limit(1)
    )

    if pending_item_id is None:
        latest_job = db.scalar(
            select(ExtractionJob)
            .where(ExtractionJob.report_id == report_id)
            .order_by(ExtractionJob.attempt_number.desc(), ExtractionJob.created_at.desc())
            .limit(1)
        )

        if latest_job is not None and latest_job.status == "REVIEW_REQUIRED":
            latest_job.status = "COMPLETED"
            report = db.get(FinancialReport, report_id)
            report.status = "COMPLETED"
            latest_job.finished_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(item)

    return item
@router.post(
    "/{company_id}/reports/{report_id}/metrics",
    response_model=list[MetricResultResponse],
    status_code=status.HTTP_201_CREATED,
)
def calculate_my_report_metrics(
    company_id: UUID,
    report_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[MetricResultResponse]:
    report = db.scalar(
        select(FinancialReport)
        .join(
            CompanyProfile,
            CompanyProfile.id == FinancialReport.company_profile_id,
        )
        .where(
            FinancialReport.id == report_id,
            FinancialReport.company_profile_id == company_id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
            FinancialReport.uploaded_by_user_id == current_user.id,
            FinancialReport.origin == "USER_UPLOAD",
        )
        .with_for_update(of=FinancialReport)
    )

    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found",
        )

    try:
        run = calculate_and_save_report_metrics(db, report)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    results = db.scalars(
        select(MetricResult)
        .where(MetricResult.metric_run_id == run.id)
        .order_by(MetricResult.metric_code)
    ).all()

    return list(results)
@router.get(
    "/{company_id}/metric-runs/{metric_run_id}/results",
    response_model=list[MetricResultResponse],
)
def get_my_metric_run_results(
    company_id: UUID,
    metric_run_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[MetricResultResponse]:
    run = db.scalar(
        select(MetricRun)
        .join(
            CompanyProfile,
            CompanyProfile.id == MetricRun.company_profile_id,
        )
        .where(
            MetricRun.id == metric_run_id,
            MetricRun.company_profile_id == company_id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
        )
    )

    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Metric run not found",
        )

    if run.status != "COMPLETED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Metric run is not completed",
        )

    results = db.scalars(
        select(MetricResult)
        .where(MetricResult.metric_run_id == run.id)
        .order_by(MetricResult.metric_code)
    ).all()

    return list(results)
@router.get(
    "/{company_id}/metric-runs/{metric_run_id}"
    "/results/{metric_result_id}/inputs",
    response_model=list[MetricInputResponse],
)
def get_my_metric_result_inputs(
    company_id: UUID,
    metric_run_id: UUID,
    metric_result_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[MetricInputResponse]:
    run = db.scalar(
        select(MetricRun)
        .join(
            CompanyProfile,
            CompanyProfile.id == MetricRun.company_profile_id,
        )
        .where(
            MetricRun.id == metric_run_id,
            MetricRun.company_profile_id == company_id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
        )
    )

    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Metric run not found",
        )

    result = db.scalar(
        select(MetricResult).where(
            MetricResult.id == metric_result_id,
            MetricResult.metric_run_id == run.id,
        )
    )

    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Metric result not found",
        )

    rows = db.execute(
        select(MetricInput, StatementItem)
        .join(
            StatementItem,
            StatementItem.id == MetricInput.statement_item_id,
        )
        .where(MetricInput.metric_result_id == result.id)
        .order_by(MetricInput.display_order)
    ).all()

    return [
        MetricInputResponse(
            id=metric_input.id,
            metric_result_id=metric_input.metric_result_id,
            statement_item_id=item.id,
            input_role=metric_input.input_role,
            display_order=metric_input.display_order,
            normalized_code=item.normalized_code,
            raw_label=item.raw_label,
            raw_value_text=item.raw_value_text,
            value=item.value,
            unit=item.unit,
            value_status=item.value_status,
            statement_type=item.statement_type,
            period_end=item.period_end,
            source_page=item.source_page,
        )
        for metric_input, item in rows
    ]

@router.post(
    "/{company_id}/reports/{report_id}/retry",
    response_model=ReportUploadAccepted, status_code=status.HTTP_202_ACCEPTED,
)
def retry_private_report(
    company_id: UUID,
    report_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    report = db.scalar(
        select(FinancialReport)
        .join(CompanyProfile, CompanyProfile.id == FinancialReport.company_profile_id)
        .where(
            FinancialReport.id == report_id,
            FinancialReport.company_profile_id == company_id,
            FinancialReport.uploaded_by_user_id == current_user.id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
        )
        .with_for_update(of=FinancialReport)
    )
    if report is None:
        raise HTTPException(404, "Report not found")
    previous = db.scalar(
        select(ExtractionJob).where(ExtractionJob.report_id == report.id)
        .order_by(ExtractionJob.attempt_number.desc(), ExtractionJob.created_at.desc()).limit(1)
    )
    has_extracted_items = db.scalar(
        select(StatementItem.id)
        .where(StatementItem.report_id == report.id)
        .limit(1)
    ) is not None
    can_retry_empty_review = (
        previous is not None
        and previous.status == "REVIEW_REQUIRED"
        and not has_extracted_items
    )
    if (
        previous is None
        or (previous.status != "FAILED" and not can_retry_empty_review)
        or not report.storage_key
    ):
        raise HTTPException(409, "Only failed report extractions can be retried")
    report.status = "UPLOADED"
    job = ExtractionJob(report_id=report.id, status="QUEUED",
                        attempt_number=previous.attempt_number + 1)
    db.add(job)
    enqueue_report_extraction(db, job)
    db.commit()
    return ReportUploadAccepted(
        report_id=report.id, extraction_job_id=job.id, job_status=job.status,
        message="Report extraction queued for retry",
    )


@router.post(
    "/{company_id}/reports/{report_id}/statement-items",
    response_model=StatementItemResponse, status_code=status.HTTP_201_CREATED,
)
def add_my_statement_item(
    company_id: UUID,
    report_id: UUID,
    payload: ImportedItem,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    report = db.scalar(
        select(FinancialReport)
        .join(CompanyProfile, CompanyProfile.id == FinancialReport.company_profile_id)
        .where(
            FinancialReport.id == report_id,
            FinancialReport.company_profile_id == company_id,
            FinancialReport.uploaded_by_user_id == current_user.id,
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
        )
        .with_for_update(of=FinancialReport)
    )
    if report is None:
        raise HTTPException(404, "Report not found")
    active = db.scalar(select(ExtractionJob.id).where(
        ExtractionJob.report_id == report.id, ExtractionJob.status.in_(("QUEUED", "PROCESSING")),
    ).limit(1))
    if active:
        raise HTTPException(409, "Wait for report extraction to finish")
    try:
        fields = statement_fields(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    item = StatementItem(report_id=report.id, **fields)
    db.add(item)
    db.flush()
    record_item_change(db, item, current_user, "CREATE", {})
    db.commit()
    db.refresh(item)
    return item


@router.delete(
    "/{company_id}/reports/{report_id}/statement-items",
    response_model=dict[str, int],
)
def delete_all_my_report_statement_items(
    company_id: UUID,
    report_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    """Remove all unreviewed extracted items and make the PDF retryable."""
    report = db.scalar(
        select(FinancialReport)
        .join(CompanyProfile, CompanyProfile.id == FinancialReport.company_profile_id)
        .where(
            FinancialReport.id == report_id,
            FinancialReport.company_profile_id == company_id,
            FinancialReport.uploaded_by_user_id == current_user.id,
            FinancialReport.origin == "USER_UPLOAD",
            CompanyProfile.owner_user_id == current_user.id,
            CompanyProfile.scope == "PRIVATE",
        )
        .with_for_update(of=FinancialReport)
    )
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")

    latest_job = db.scalar(
        select(ExtractionJob)
        .where(ExtractionJob.report_id == report.id)
        .order_by(ExtractionJob.attempt_number.desc(), ExtractionJob.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    if latest_job is None or latest_job.status != "REVIEW_REQUIRED":
        raise HTTPException(
            status_code=409,
            detail="Only extracted reports waiting for review can be cleared",
        )

    items = list(db.scalars(
        select(StatementItem)
        .where(StatementItem.report_id == report.id)
        .with_for_update()
    ).all())
    if any(item.review_status != "PENDING_REVIEW" for item in items):
        raise HTTPException(
            status_code=409,
            detail="Clear is allowed only while every statement item is pending review",
        )

    item_ids = [item.id for item in items]
    if item_ids:
        db.execute(delete(MetricInput).where(MetricInput.statement_item_id.in_(item_ids)))
        db.execute(delete(StatementItem).where(StatementItem.id.in_(item_ids)))

    latest_job.status = "FAILED"
    latest_job.error_message = "Extracted items were cleared by the report owner. Retry extraction to recreate them."
    latest_job.finished_at = datetime.now(timezone.utc)
    report.status = "FAILED"
    db.commit()
    return {"deleted_count": len(item_ids)}


@router.delete("/{company_id}/reports/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_my_report(
    company_id: UUID,
    report_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    company = db.scalar(select(CompanyProfile).where(
        CompanyProfile.id == company_id,
        CompanyProfile.owner_user_id == current_user.id,
        CompanyProfile.scope == "PRIVATE",
    ).with_for_update())
    if company is None:
        raise HTTPException(404, "Company profile not found")
    report = db.scalar(select(FinancialReport).where(
        FinancialReport.id == report_id,
        FinancialReport.company_profile_id == company.id,
        FinancialReport.uploaded_by_user_id == current_user.id,
        FinancialReport.origin == "USER_UPLOAD",
    ).with_for_update())
    if report is None:
        raise HTTPException(404, "Report not found")
    jobs = select(ExtractionJob).where(ExtractionJob.report_id == report.id)
    if any(job.status in {"QUEUED", "PROCESSING"} for job in db.scalars(jobs)):
        raise HTTPException(409, "Wait for report extraction to finish")

    # Forecast snapshots and chat prompts may contain data from the deleted report.
    forecast_ids = select(ForecastRun.id).where(ForecastRun.company_profile_id == company.id)
    chat_ids = select(ChatSession.id).where(ChatSession.company_profile_id == company.id)
    message_ids = select(ChatMessage.id).where(ChatMessage.chat_session_id.in_(chat_ids))
    chunks = select(DocumentChunk.id).where(DocumentChunk.report_id == report.id)
    items = select(StatementItem.id).where(StatementItem.report_id == report.id)
    run_ids = select(MetricRun.id).where(
        MetricRun.company_profile_id == company.id,
        (MetricRun.report_id == report.id) | (
            MetricRun.report_id.is_(None) & (MetricRun.period_end == report.period_end)
        ),
    )
    result_ids = select(MetricResult.id).where(MetricResult.metric_run_id.in_(run_ids))

    db.execute(delete(ForecastPoint).where(ForecastPoint.forecast_run_id.in_(forecast_ids)))
    db.execute(delete(ForecastRun).where(ForecastRun.id.in_(forecast_ids)))
    db.execute(delete(Citation).where(
        Citation.chat_message_id.in_(message_ids) | Citation.document_chunk_id.in_(chunks)
    ))
    db.execute(delete(ChatMessage).where(ChatMessage.id.in_(message_ids)))
    db.execute(delete(ChatSession).where(ChatSession.id.in_(chat_ids)))
    db.execute(delete(DocumentChunk).where(DocumentChunk.id.in_(chunks)))
    db.execute(delete(MetricInput).where(
        MetricInput.metric_result_id.in_(result_ids) | MetricInput.statement_item_id.in_(items)
    ))
    db.execute(delete(MetricResult).where(MetricResult.metric_run_id.in_(run_ids)))
    db.execute(delete(MetricRun).where(MetricRun.id.in_(run_ids)))
    db.execute(delete(StatementItemAudit).where(StatementItemAudit.statement_item_id.in_(items)))
    db.execute(delete(StatementItem).where(StatementItem.id.in_(items)))
    db.execute(delete(ExtractionJob).where(ExtractionJob.report_id == report.id))

    storage_key = report.storage_key
    path = get_private_pdf_path(storage_key) if storage_key else None
    db.delete(report)
    db.commit()
    if path is not None:
        path.unlink(missing_ok=True)
