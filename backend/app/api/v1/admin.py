from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.dependencies import require_admin
from app.db.dependencies import get_db
from app.models.company_profile import CompanyProfile
from app.models.background_task import BackgroundTask
from app.models.data_quality_issue import DataQualityIssue
from app.models.data_source import DataSource
from app.models.document_chunk import DocumentChunk
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.sync_run import SyncRun
from app.models.statement_item import StatementItem
from app.models.statement_item_audit import StatementItemAudit
from app.models.user import User
from app.schemas.company import CompanyProfileCreate, CompanySummary, PrivateCompanyUpdate
from app.schemas.statement_item import StatementItemResponse, StatementItemReviewDecision
from app.schemas.sync_run import SyncRunResponse
from app.services.background_tasks import enqueue_hnx_sync
from app.services.vnstock_sync_service import TICKER_PATTERN, find_shared_company
from app.services.metric_run_service import calculate_and_save_report_metrics
from app.services.statement_item_audit import item_snapshot, record_item_change

router = APIRouter(prefix="/admin", tags=["Administration"], dependencies=[Depends(require_admin)])


class SourceSettings(BaseModel):
    name: str = Field(min_length=1, max_length=255, pattern=r"\S")
    is_active: bool = True


class SyncRequest(BaseModel):
    fiscal_year: int = Field(ge=1900, le=2100)
    market_code: Literal["NY", "UC"] | None = None
    source_code: Literal["HNX", "VNSTOCK"] = "HNX"
    confirmed_consolidated_calendar_year: bool = False


class VnstockBatchRequest(BaseModel):
    company_ids: list[UUID] = Field(min_length=1, max_length=50)
    fiscal_year: int = Field(ge=1900, le=2100)
    confirmed_consolidated_calendar_year: Literal[True]


@router.post("/companies", response_model=CompanySummary, status_code=201)
def create_shared_company(payload: CompanyProfileCreate, db: Session = Depends(get_db)):
    if not payload.name.strip():
        raise HTTPException(422, "Company name cannot be blank")
    company = CompanyProfile(
        scope="SHARED", name=payload.name.strip(),
        country_code=payload.country_code, industry=payload.industry,
        ticker_symbol=(payload.ticker_symbol or "").strip().upper() or None,
    )
    db.add(company)
    db.commit()
    db.refresh(company)
    return company


@router.put("/sources/hnx")
def configure_hnx(payload: SourceSettings, db: Session = Depends(get_db)):
    source = db.scalar(select(DataSource).where(DataSource.source_code == "HNX"))
    if source is None:
        source = DataSource(source_code="HNX", source_type="SCRAPER", base_url="https://www.hnx.vn")
        db.add(source)
    source.name = payload.name.strip()
    source.is_active = payload.is_active
    db.commit()
    return {"id": source.id, "source_code": source.source_code, "is_active": source.is_active}


@router.put("/sources/vnstock")
def configure_vnstock(payload: SourceSettings, db: Session = Depends(get_db)):
    source = db.scalar(select(DataSource).where(DataSource.source_code == "VNSTOCK"))
    if source is None:
        source = DataSource(source_code="VNSTOCK", source_type="API", base_url="https://www.vnstocks.com")
        db.add(source)
    source.name = payload.name.strip()
    source.is_active = payload.is_active
    db.commit()
    return {"id": source.id, "source_code": source.source_code, "is_active": source.is_active}


@router.get("/sources")
def list_sources(db: Session = Depends(get_db)):
    sources = db.scalars(select(DataSource).order_by(DataSource.source_code))
    return [
        {"id": source.id, "name": source.name, "source_code": source.source_code,
         "source_type": source.source_type, "base_url": source.base_url, "is_active": source.is_active}
        for source in sources
    ]


@router.post("/companies/{company_id}/sync", status_code=202)
def queue_sync(
    company_id: UUID, payload: SyncRequest,
    db: Session = Depends(get_db),
):
    company = db.scalar(select(CompanyProfile).where(
        CompanyProfile.id == company_id, CompanyProfile.scope == "SHARED",
    ).with_for_update())
    if company is None:
        raise HTTPException(404, "Shared company not found")
    if not company.ticker_symbol:
        raise HTTPException(422, "The company has no ticker symbol")
    if payload.source_code == "HNX" and not payload.market_code:
        raise HTTPException(422, "Hãy chọn thị trường cho nguồn HNX.")
    if payload.source_code == "VNSTOCK" and (payload.market_code or not payload.confirmed_consolidated_calendar_year):
        raise HTTPException(422, "Hãy xác nhận dữ liệu hợp nhất và năm tài chính theo năm dương lịch.")
    source = db.scalar(select(DataSource).where(DataSource.source_code == payload.source_code))
    if source is None or not source.is_active:
        raise HTTPException(409, f"Nguồn {payload.source_code} chưa được bật.")
    if payload.market_code:
        task = enqueue_hnx_sync(
            db, company_id=company.id, source_id=source.id,
            fiscal_year=payload.fiscal_year, market_code=payload.market_code,
        )
    else:
        existing = db.scalar(select(BackgroundTask).where(
            BackgroundTask.task_type == "VNSTOCK_SYNC",
            BackgroundTask.company_profile_id == company.id,
            BackgroundTask.data_source_id == source.id,
            BackgroundTask.fiscal_year == payload.fiscal_year,
            BackgroundTask.status.in_(("QUEUED", "PROCESSING")),
        ).limit(1))
        if existing is not None:
            return {"id": existing.id, "status": existing.status}
        task = BackgroundTask(
            task_type="VNSTOCK_SYNC", company_profile_id=company.id,
            data_source_id=source.id, fiscal_year=payload.fiscal_year,
        )
        db.add(task)
    db.commit()
    db.refresh(task)
    return {"id": task.id, "status": task.status}


@router.post("/companies/sync-vnstock", status_code=202)
def queue_vnstock_batch(payload: VnstockBatchRequest, db: Session = Depends(get_db)):
    source = db.scalar(select(DataSource).where(DataSource.source_code == "VNSTOCK"))
    if source is None or not source.is_active:
        raise HTTPException(409, "Nguồn VNSTOCK chưa được bật.")

    company_ids = set(payload.company_ids)
    companies = db.scalars(
        select(CompanyProfile)
        .where(CompanyProfile.id.in_(company_ids), CompanyProfile.scope == "SHARED")
        .order_by(CompanyProfile.id)
        .with_for_update()
    ).all()
    if len(companies) != len(company_ids):
        raise HTTPException(404, "Một hoặc nhiều doanh nghiệp chia sẻ không tồn tại.")
    if any(not (company.ticker_symbol or "").strip() for company in companies):
        raise HTTPException(422, "Tất cả doanh nghiệp đã chọn phải có mã cổ phiếu.")

    already_queued = set(db.scalars(
        select(BackgroundTask.company_profile_id).where(
            BackgroundTask.task_type == "VNSTOCK_SYNC",
            BackgroundTask.data_source_id == source.id,
            BackgroundTask.fiscal_year == payload.fiscal_year,
            BackgroundTask.company_profile_id.in_(company_ids),
            BackgroundTask.status.in_(("QUEUED", "PROCESSING")),
        )
    ))
    tasks = [
        BackgroundTask(
            task_type="VNSTOCK_SYNC", company_profile_id=company.id,
            data_source_id=source.id, fiscal_year=payload.fiscal_year,
        )
        for company in companies if company.id not in already_queued
    ]
    db.add_all(tasks)
    db.commit()
    return {"queued": len(tasks), "already_queued": len(already_queued)}


class VnstockTickerImport(BaseModel):
    ticker_symbol: str = Field(pattern=TICKER_PATTERN)
    fiscal_year: int = Field(ge=1900, le=2100)
    confirmed_consolidated_calendar_year: Literal[True]


@router.post("/companies/import-vnstock", status_code=202)
def queue_vnstock_ticker(payload: VnstockTickerImport, db: Session = Depends(get_db)):
    source = db.scalar(select(DataSource).where(
        DataSource.source_code == "VNSTOCK", DataSource.is_active.is_(True),
    ).with_for_update())
    if source is None:
        raise HTTPException(409, "Nguồn VNSTOCK chưa được bật.")

    company = find_shared_company(db, payload.ticker_symbol)
    if company is not None:
        db.scalar(select(CompanyProfile.id).where(CompanyProfile.id == company.id).with_for_update())
    match = BackgroundTask.ticker_symbol == payload.ticker_symbol
    if company is not None:
        match = or_(match, BackgroundTask.company_profile_id == company.id)
    existing = db.scalar(select(BackgroundTask).where(
        BackgroundTask.task_type == "VNSTOCK_SYNC",
        BackgroundTask.data_source_id == source.id,
        BackgroundTask.fiscal_year == payload.fiscal_year,
        BackgroundTask.status.in_(("QUEUED", "PROCESSING")), match,
    ).limit(1))
    if existing is not None:
        return {"id": existing.id, "status": existing.status, "already_queued": True}

    task = BackgroundTask(
        task_type="VNSTOCK_SYNC", ticker_symbol=payload.ticker_symbol,
        company_profile_id=company.id if company else None,
        data_source_id=source.id, fiscal_year=payload.fiscal_year,
    )
    db.add(task)
    db.commit()
    return {"id": task.id, "status": task.status, "already_queued": False}


@router.get("/sync-runs", response_model=list[SyncRunResponse])
def list_sync_runs(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    duplicate_records = (
        select(func.count(DataQualityIssue.id)).where(
            DataQualityIssue.sync_run_id == SyncRun.id,
            DataQualityIssue.issue_code == "DUPLICATE_EXTERNAL_REPORT",
        ).correlate(SyncRun).scalar_subquery()
    )
    rows = db.execute(
        select(SyncRun, DataSource.source_code, duplicate_records)
        .join(DataSource, DataSource.id == SyncRun.data_source_id)
        .order_by(SyncRun.started_at.desc()).limit(limit)
    )
    return [
        SyncRunResponse.model_validate(run).model_copy(update={
            "source_code": source_code, "duplicate_records": count,
        })
        for run, source_code, count in rows
    ]


@router.get("/background-tasks")
def list_background_tasks(
    limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db),
    shared_only: bool = False,
):
    query = select(BackgroundTask)
    if shared_only:
        query = query.outerjoin(ExtractionJob, ExtractionJob.id == BackgroundTask.extraction_job_id).outerjoin(
            FinancialReport, FinancialReport.id == ExtractionJob.report_id
        ).outerjoin(CompanyProfile, CompanyProfile.id == func.coalesce(
            BackgroundTask.company_profile_id, FinancialReport.company_profile_id
        )).where(or_(
            CompanyProfile.scope == "SHARED",
            (BackgroundTask.task_type == "VNSTOCK_SYNC") & BackgroundTask.company_profile_id.is_(None),
        ))
    tasks = db.scalars(query.order_by(BackgroundTask.created_at.desc()).limit(limit))
    return [
        {
            "id": task.id,
            "task_type": task.task_type,
            "status": task.status,
            "extraction_job_id": task.extraction_job_id,
            "company_profile_id": task.company_profile_id,
            "fiscal_year": task.fiscal_year,
            "ticker_symbol": task.ticker_symbol,
            "attempt_count": task.attempt_count,
            "max_attempts": task.max_attempts,
            "available_at": task.available_at,
            "locked_at": task.locked_at,
            "created_at": task.created_at,
            "finished_at": task.finished_at,
            "last_error": task.last_error,
        }
        for task in tasks
    ]


@router.get("/extraction-jobs")
def list_extraction_jobs(
    limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db),
):
    jobs = db.scalars(
        select(ExtractionJob).join(FinancialReport, FinancialReport.id == ExtractionJob.report_id)
        .where(FinancialReport.origin == "EXTERNAL")
        .order_by(ExtractionJob.created_at.desc()).limit(limit)
    )
    return [
        {"id": job.id, "report_id": job.report_id, "status": job.status,
         "attempt_number": job.attempt_number, "created_at": job.created_at}
        for job in jobs
    ]


@router.patch("/companies/{company_id}", response_model=CompanySummary)
def update_shared_company(
    company_id: UUID, payload: PrivateCompanyUpdate, db: Session = Depends(get_db),
):
    company = db.get(CompanyProfile, company_id)
    if company is None or company.scope != "SHARED":
        raise HTTPException(404, "Shared company not found")
    fields = payload.model_dump(exclude_unset=True)
    if "name" in fields and not (fields["name"] or "").strip():
        raise HTTPException(422, "Company name cannot be blank")
    for key, value in fields.items():
        setattr(company, key, value.strip() if isinstance(value, str) else value)
    db.commit()
    db.refresh(company)
    return company


def shared_report(db: Session, report_id: UUID, *, lock: bool = False) -> FinancialReport:
    query = select(FinancialReport).join(
        CompanyProfile, CompanyProfile.id == FinancialReport.company_profile_id
    ).where(
        FinancialReport.id == report_id, CompanyProfile.scope == "SHARED",
        FinancialReport.origin == "EXTERNAL",
    )
    if lock:
        query = query.with_for_update(of=FinancialReport)
    report = db.scalar(query)
    if report is None:
        raise HTTPException(404, "Shared report not found")
    return report


@router.get("/reports/{report_id}/statement-items", response_model=list[StatementItemResponse])
def list_shared_items(report_id: UUID, db: Session = Depends(get_db)):
    shared_report(db, report_id)
    return list(db.scalars(select(StatementItem).where(StatementItem.report_id == report_id)
                           .order_by(StatementItem.period_end, StatementItem.source_page, StatementItem.id)))


@router.post("/reports/{report_id}/statement-items/{item_id}/review", response_model=StatementItemResponse)
def review_shared_item(
    report_id: UUID, item_id: UUID, payload: StatementItemReviewDecision,
    admin: User = Depends(require_admin), db: Session = Depends(get_db),
):
    report = shared_report(db, report_id, lock=True)
    item = db.get(StatementItem, item_id)
    if item is None or item.report_id != report_id:
        raise HTTPException(404, "Statement item not found")
    if item.review_status != "PENDING_REVIEW":
        raise HTTPException(409, "Only pending items can be reviewed")
    before = item_snapshot(item)
    item.review_status = payload.review_status
    record_item_change(db, item, admin, "REVIEW", before)
    db.flush()
    pending = db.scalar(select(StatementItem.id).where(
        StatementItem.report_id == report_id, StatementItem.review_status == "PENDING_REVIEW",
    ).limit(1))
    if pending is None:
        job = db.scalar(select(ExtractionJob).where(ExtractionJob.report_id == report_id)
                        .order_by(ExtractionJob.attempt_number.desc()).limit(1))
        if job is not None and job.status == "REVIEW_REQUIRED":
            job.status = "COMPLETED"
            report.status = "COMPLETED"
            job.finished_at = datetime.now(timezone.utc)
        elif job is None and report.status == "REVIEW_REQUIRED":
            source = db.get(DataSource, report.data_source_id)
            if source is not None and source.source_code == "VNSTOCK":
                report.status = "COMPLETED" if db.scalar(select(StatementItem.id).where(
                    StatementItem.report_id == report.id,
                    StatementItem.review_status == "APPROVED",
                ).limit(1)) else "FAILED"
    db.commit()
    db.refresh(item)
    return item


@router.post("/reports/{report_id}/metrics", status_code=201)
def calculate_shared_metrics(report_id: UUID, db: Session = Depends(get_db)):
    report = shared_report(db, report_id, lock=True)
    try:
        run = calculate_and_save_report_metrics(db, report)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"run_id": run.id, "status": run.status}


@router.get("/reports/{report_id}/statement-audits")
def list_shared_audits(report_id: UUID, db: Session = Depends(get_db)):
    shared_report(db, report_id)
    rows = db.scalars(select(StatementItemAudit).join(
        StatementItem, StatementItem.id == StatementItemAudit.statement_item_id
    ).where(StatementItem.report_id == report_id)
        .order_by(StatementItemAudit.created_at.desc()).limit(200))
    return [
        {"id": row.id, "statement_item_id": row.statement_item_id, "user_id": row.user_id,
         "action": row.action, "before": row.before, "after": row.after, "created_at": row.created_at}
        for row in rows
    ]


QualityStatus = Literal["OPEN", "APPROVED", "REJECTED", "RESOLVED"]


class QualityIssueResponse(BaseModel):
    id: UUID
    issue_code: str
    severity: str
    status: QualityStatus
    description: str
    report_id: UUID | None
    sync_run_id: UUID | None
    reviewed_by_user_id: UUID | None
    resolution_note: str | None
    created_at: datetime
    resolved_at: datetime | None


class QualityDecision(BaseModel):
    status: Literal["APPROVED", "REJECTED", "RESOLVED"]
    resolution_note: str = Field(min_length=1, max_length=2000, pattern=r"\S")


def shared_quality_issues():
    shared_reports = select(FinancialReport.id).join(
        CompanyProfile, CompanyProfile.id == FinancialReport.company_profile_id
    ).where(CompanyProfile.scope == "SHARED", FinancialReport.origin == "EXTERNAL")
    return select(DataQualityIssue).where(or_(
        DataQualityIssue.report_id.in_(shared_reports),
        DataQualityIssue.report_id.is_(None) & DataQualityIssue.sync_run_id.is_not(None),
    ))


@router.get("/data-quality-issues", response_model=list[QualityIssueResponse])
def list_quality_issues(
    status: QualityStatus | None = None,
    report_id: UUID | None = None,
    sync_run_id: UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    query = shared_quality_issues()
    if status is not None:
        query = query.where(DataQualityIssue.status == status)
    if report_id is not None:
        query = query.where(DataQualityIssue.report_id == report_id)
    if sync_run_id is not None:
        query = query.where(DataQualityIssue.sync_run_id == sync_run_id)
    return list(db.scalars(query.order_by(DataQualityIssue.created_at.desc(), DataQualityIssue.id).limit(limit)))


@router.patch("/data-quality-issues/{issue_id}", response_model=QualityIssueResponse)
def resolve_quality_issue(
    issue_id: UUID, payload: QualityDecision,
    admin: User = Depends(require_admin), db: Session = Depends(get_db),
):
    issue = db.scalar(shared_quality_issues().where(DataQualityIssue.id == issue_id).with_for_update())
    if issue is None:
        raise HTTPException(404, "Không tìm thấy ngoại lệ dữ liệu chung.")
    if issue.status != "OPEN":
        raise HTTPException(409, "Ngoại lệ này đã được xử lý. Hãy làm mới danh sách.")
    issue.status = payload.status
    issue.resolution_note = payload.resolution_note.strip()
    issue.reviewed_by_user_id = admin.id
    issue.resolved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(issue)
    return issue


class PublicDocument(BaseModel):
    title: str = Field(min_length=1, max_length=255, pattern=r"\S")
    source_url: HttpUrl
    content: str = Field(min_length=1, max_length=100000, pattern=r"\S")


@router.post("/reports/{report_id}/public-documents", status_code=201)
def add_public_document(
    report_id: UUID, payload: PublicDocument, db: Session = Depends(get_db),
):
    report = shared_report(db, report_id, lock=True)
    job = db.scalar(select(ExtractionJob).where(ExtractionJob.report_id == report.id)
                    .order_by(ExtractionJob.attempt_number.desc()).limit(1))
    if job is not None and job.status in {"QUEUED", "PROCESSING"}:
        raise HTTPException(409, "Wait for the report extraction to finish")
    source_url = str(payload.source_url)
    if payload.source_url.username or payload.source_url.password or len(source_url) > 1000:
        raise HTTPException(422, "Provide a public document URL without credentials")
    duplicate = db.scalar(select(DocumentChunk.id).where(
        DocumentChunk.report_id == report.id, DocumentChunk.source_url == source_url
    ).limit(1))
    if duplicate:
        raise HTTPException(409, "Document already exists for this report")
    highest = db.scalar(select(func.max(DocumentChunk.chunk_index)).where(
        DocumentChunk.report_id == report.id
    ))
    text = payload.content.strip()
    start = highest + 1 if highest is not None else 0
    chunks = [
        DocumentChunk(report_id=report.id, chunk_index=index, section_title=payload.title.strip(),
                      source_url=source_url, content=text[offset:offset + 2500])
        for index, offset in enumerate(range(0, len(text), 2300), start)
    ]
    db.add_all(chunks)
    db.commit()
    return {"report_id": report.id, "chunks_created": len(chunks)}
