from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from google.genai.errors import ClientError, ServerError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1 import chat
from app.core.security import create_access_token
from app.db.base import Base
from app.db.dependencies import get_db
from app.main import app
from app.models.background_task import BackgroundTask
from app.models.company_profile import CompanyProfile
from app.models.data_quality_issue import DataQualityIssue
from app.models.data_source import DataSource
from app.models.document_chunk import DocumentChunk
from app.models.extraction_job import ExtractionJob
from app.models.financial_report import FinancialReport
from app.models.statement_item import StatementItem
from app.models.sync_run import SyncRun
from app.models.user import User
from app.services.background_tasks import enqueue_report_extraction
from app.services.metric_run_service import calculate_and_save_report_metrics


@pytest.fixture
def api(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(engine, expire_on_commit=False)

    def get_test_db():
        with session() as db:
            yield db

    monkeypatch.setenv("JWT_SECRET_KEY", "test-only-secret-used-by-isolated-finsight-api")
    monkeypatch.setitem(app.dependency_overrides, get_db, get_test_db)
    with session() as db, TestClient(app) as client:
        admin, owner, other = User(role="ADMIN"), User(), User()
        db.add_all([admin, owner, other])
        db.flush()
        shared = CompanyProfile(name="Alpha Steel", scope="SHARED", industry="Steel")
        peer = CompanyProfile(name="Beta Steel", scope="SHARED", industry="Steel")
        private = CompanyProfile(name="Private Steel", scope="PRIVATE", owner_user_id=owner.id)
        db.add_all([shared, peer, private, DataSource(source_code="HNX", name="HNX", source_type="SCRAPER")])
        db.commit()
        yield client, db, admin, owner, other, shared, peer, private
    engine.dispose()


def auth(user):
    token, _ = create_access_token(str(user.id))
    return {"Authorization": f"Bearer {token}"}


def report(db, company, year):
    shared = company.scope == "SHARED"
    source_id = db.scalar(select(DataSource.id).where(DataSource.source_code == "HNX")) if shared else None
    row = FinancialReport(
        company_profile_id=company.id, origin="EXTERNAL" if shared else "USER_UPLOAD",
        data_source_id=source_id, uploaded_by_user_id=company.owner_user_id,
        report_type="ANNUAL", statement_scope="CONSOLIDATED",
        fiscal_year=year, period_start=date(year, 1, 1), period_end=date(year, 12, 31),
        currency="VND", original_filename=f"annual-{year}.pdf", status="COMPLETED",
    )
    db.add(row)
    db.flush()
    return row


def item(db, report, value, *, code="NET_REVENUE", label="Doanh thu thuần", page=11,
         unit="VND", review="APPROVED"):
    row = StatementItem(
        report_id=report.id, statement_type="INCOME_STATEMENT", period_end=report.period_end,
        normalized_code=code, raw_label=label, raw_value_text=str(value),
        value=Decimal(value), unit=unit, source_page=page, value_status="PRESENT", review_status=review,
    )
    db.add(row)
    db.flush()
    return row


def test_guest_metrics_compare_and_trace_inputs_without_exposing_private_data(api):
    client, db, _, owner, other, shared, peer, private = api
    for company, revenue in [(shared, 100), (peer, 200), (private, 900)]:
        source = report(db, company, 2025)
        item(db, source, revenue)
        item(db, source, revenue // 5, code="GROSS_PROFIT", label="Lợi nhuận gộp", page=12)
        calculate_and_save_report_metrics(db, source)
    db.commit()

    root = f"/api/v1/analytics/{shared.id}"
    results = client.get(root + "/metrics", params={"frequency": "ANNUAL"}).raise_for_status().json()
    margin = next(row for row in results if row["metric_code"] == "GROSS_PROFIT_MARGIN")
    url = f"{root}/metrics/{margin['id']}/inputs"
    detail = client.get(url).raise_for_status().json()
    assert detail["formula"]
    assert Decimal(detail["result"]["value"]) == 20
    assert {row["item"]["source_page"] for row in detail["inputs"]} == {11, 12}
    assert all(row["report_filename"] == "annual-2025.pdf" for row in detail["inputs"])
    assert all(row["source"].endswith("/file") for row in detail["inputs"])
    missing = next(row for row in results if row["metric_code"] == "ROE")
    unavailable = client.get(f"{root}/metrics/{missing['id']}/inputs").raise_for_status().json()
    assert unavailable["result"]["value"] is None
    assert unavailable["result"]["explanation"]
    private_url = f"/api/v1/analytics/{private.id}/metrics"
    assert client.get(private_url).status_code == 404
    assert client.get(private_url, headers=auth(other)).status_code == 404
    private_rows = client.get(private_url, headers=auth(owner)).raise_for_status().json()
    assert client.get(f"{root}/metrics/{private_rows[0]['id']}/inputs").status_code == 404
    comparison = client.get("/api/v1/companies/compare", params=[
        ("company_ids", str(shared.id)), ("company_ids", str(peer.id)),
        ("metric_code", "GROSS_PROFIT_MARGIN"), ("period_end", "2025-12-31"),
    ]).raise_for_status().json()
    assert len(comparison) == 2
    approved = client.get("/api/v1/companies/compare", params=[
        ("company_ids", str(shared.id)), ("company_ids", str(peer.id)),
        ("metric_code", "NET_REVENUE"), ("period_end", "2025-12-31"),
    ]).raise_for_status().json()
    assert {Decimal(row["value"]) for row in approved} == {100, 200}
    assert all(row["result_status"] == "APPROVED" for row in approved)
    assert client.get(f"/api/v1/companies/{shared.id}/reports").raise_for_status().json()


def test_guest_reads_forecast_and_compares_new_approved_value_with_source(api):
    client, db, admin, _, _, shared, _, _ = api
    for year, value in [(2023, 100), (2024, 120), (2025, 150)]:
        item(db, report(db, shared, year), value)
    db.commit()
    root = f"/api/v1/analytics/{shared.id}/forecasts"
    created = client.post(root, headers=auth(admin), params={"horizon_periods": 2}).raise_for_status().json()
    assert created["run"]["algorithm_name"] == "Drift"
    assert Decimal(created["holdout_absolute_error"]) == 10
    url = root + "/" + created["run"]["id"]
    newer = report(db, shared, 2026)
    newest_item = item(db, newer, 0, page=8, review="PENDING_REVIEW")
    db.commit()
    assert client.get(url).raise_for_status().json()["actuals"][0]["actual_value"] is None
    newest_item.review_status = "APPROVED"
    db.commit()
    assert len(client.get(root).raise_for_status().json()) == 1
    first, second = client.get(url).raise_for_status().json()["actuals"]
    assert (Decimal(first["actual_value"]), Decimal(first["absolute_error"])) == (0, 175)
    assert first["source_report_id"] == str(newer.id) and first["source_page"] == 8
    assert second["actual_value"] is None and second["absolute_error"] is None


def test_report_scoped_followup_reopens_sources_and_preserves_order(api, monkeypatch, tmp_path):
    client, db, _, owner, other, _, _, private = api
    first = report(db, private, 2024)
    second = report(db, private, 2025)
    first.storage_key = "fixture.pdf"
    from pypdf import PdfWriter
    from app.services import file_storage
    writer = PdfWriter()
    for _ in range(7):
        writer.add_blank_page(300, 400)
    writer.write(tmp_path / first.storage_key)
    monkeypatch.setattr(file_storage, "STORAGE_DIR", tmp_path)
    db.add_all([
        DocumentChunk(report_id=first.id, chunk_index=0, page_start=7, page_end=7, content="Net revenue 125 VND"),
        DocumentChunk(report_id=second.id, chunk_index=0, page_start=8, page_end=8, content="Net revenue 925 VND"),
    ])
    db.commit()
    calls = []

    class Gemini:
        def __init__(self, **kwargs):
            self.models = self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def generate_content(self, **kwargs):
            calls.append(kwargs["contents"])
            return SimpleNamespace(text='{"answer":"Source [1].","citations":[1]}')

    monkeypatch.setenv("GEMINI_API_KEY", "fixture-key")
    monkeypatch.setattr(chat.genai, "Client", Gemini)
    root = f"/api/v1/analytics/{private.id}"
    headers = auth(owner)
    reply = client.post(root + "/questions", headers=headers, json={
        "text": "What was net revenue?", "report_id": str(first.id),
    }).raise_for_status().json()
    session_id = reply["session_id"]
    url = root + f"/chats/{session_id}"
    followup = client.post(root + "/questions", headers=headers, json={
        "text": "And in VND?", "session_id": session_id,
    }).raise_for_status().json()
    assert followup["session_id"] == session_id
    assert "Earlier questions" in calls[-1] and "What was net revenue?" in calls[-1]
    assert all("125" in prompt and "925" not in prompt for prompt in calls)
    assert followup["citations"][0]["report_id"] == str(first.id)
    assert followup["citations"][0]["page"] == 7
    document_url = followup["citations"][0]["source"]
    assert document_url.endswith("/file")
    assert client.get(document_url, headers=headers).raise_for_status().content.startswith(b"%PDF-")
    assert client.get(document_url, headers=auth(other)).status_code == 404
    sessions = client.get(root + "/chats", headers=headers).raise_for_status().json()
    assert [(row["id"], row["report_id"]) for row in sessions] == [(session_id, str(first.id))]
    messages = client.get(url, headers=headers).raise_for_status().json()
    assert [message["role"] for message in messages] == ["USER", "ASSISTANT", "USER", "ASSISTANT"]
    assert messages[-1]["citations"] == followup["citations"]
    assert client.get(url, headers=auth(other)).status_code == 404
    assert client.post(root + "/questions", headers=headers, json={
        "text": "Another report?", "session_id": session_id, "report_id": str(second.id),
    }).status_code == 422


def test_chat_distinguishes_no_evidence_from_provider_quota(api, monkeypatch):
    client, db, _, owner, _, _, _, private = api
    source = report(db, private, 2025)
    db.add(DocumentChunk(report_id=source.id, chunk_index=0, content="Net revenue 1200 VND"))
    db.commit()

    class RateLimited:
        def __init__(self, **kwargs):
            raise ClientError(429, {"error": {"message": "quota", "details": [
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "17s"},
            ]}})

    monkeypatch.setenv("GEMINI_API_KEY", "fixture-key")
    monkeypatch.setattr(chat.genai, "Client", RateLimited)
    root = f"/api/v1/analytics/{private.id}"
    headers = auth(owner)
    no_evidence = client.post(root + "/questions", headers=headers, json={"text": "Unmatched topic"}).raise_for_status().json()
    assert no_evidence["answer"] == chat.NO_EVIDENCE and no_evidence["citations"] == []
    throttled = client.post(root + "/questions", headers=headers, json={"text": "What was revenue?"})
    assert throttled.status_code == 429 and throttled.headers["Retry-After"] == "17"
    assert len(client.get(root + "/chats", headers=headers).raise_for_status().json()) == 1


def test_local_trend_keeps_verified_sources_when_newer_page_is_not_indexed(api, monkeypatch):
    client, db, _, owner, _, _, _, private = api
    for year in (2023, 2024, 2025):
        source = report(db, private, year)
        item(db, source, year * 10, page=11)
        if year < 2025:
            db.add(DocumentChunk(
                report_id=source.id, chunk_index=0, page_start=11, page_end=11,
                content=f"Doanh thu thuần {year}: {year * 10} VND.",
            ))
    db.commit()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    answer = client.post(f"/api/v1/analytics/{private.id}/questions", headers=auth(owner), json={
        "text": "Doanh thu thay đổi như thế nào qua các năm?",
    }).raise_for_status().json()
    assert "Chưa tìm được trang nguồn cho các kỳ 2025." in answer["answer"]
    assert [row["period_end"] for row in answer["citations"]] == ["2023-12-31", "2024-12-31"]


def test_admin_tracks_shared_jobs_and_resolves_issues_with_audit(api):
    client, db, admin, owner, _, shared, _, private = api
    shared_report = report(db, shared, 2025)
    private_report = report(db, private, 2025)
    statement = item(db, shared_report, 100, review="PENDING_REVIEW")
    sync = SyncRun(data_source_id=shared_report.data_source_id)
    db.add(sync)
    db.flush()
    sync_issue = DataQualityIssue(sync_run_id=sync.id, issue_code="SYNC_RUN_FAILED", severity="HIGH", description="Timeout")
    shared_issue = DataQualityIssue(report_id=shared_report.id, issue_code="INVALID_EXTERNAL_REPORT", severity="MEDIUM", description="Shared issue")
    private_issue = DataQualityIssue(report_id=private_report.id, issue_code="PRIVATE", severity="HIGH", description="Private issue")
    public_job = ExtractionJob(report_id=shared_report.id, status="QUEUED", attempt_number=1)
    private_job = ExtractionJob(report_id=private_report.id, status="QUEUED", attempt_number=1)
    db.add_all([sync_issue, shared_issue, private_issue, public_job, private_job])
    db.flush()
    task = enqueue_report_extraction(db, public_job)
    enqueue_report_extraction(db, private_job)
    db.commit()

    root = "/api/v1/admin"
    issues_url = root + "/data-quality-issues"
    assert client.get(issues_url).status_code == 401
    assert client.get(issues_url, headers=auth(owner)).status_code == 403
    admin_headers = auth(admin)
    rows = client.get(issues_url + "?status=OPEN", headers=admin_headers).raise_for_status().json()
    assert {row["id"] for row in rows} == {str(sync_issue.id), str(shared_issue.id)}
    decision = {"status": "RESOLVED", "resolution_note": "  Checked against HNX  "}
    assert client.patch(f"{issues_url}/{private_issue.id}", headers=admin_headers, json=decision).status_code == 404
    assert client.patch(f"{issues_url}/{shared_issue.id}", headers=admin_headers, json={
        **decision, "resolution_note": "  ",
    }).status_code == 422
    response = client.patch(f"{issues_url}/{shared_issue.id}", headers=admin_headers, json=decision).raise_for_status().json()
    assert response["resolution_note"] == "Checked against HNX"
    assert response["reviewed_by_user_id"] == str(admin.id) and response["resolved_at"]
    assert client.patch(f"{issues_url}/{shared_issue.id}", headers=admin_headers, json=decision).status_code == 409
    jobs = client.get(root + "/background-tasks?shared_only=true", headers=admin_headers).raise_for_status().json()
    assert [job["id"] for job in jobs] == [str(task.id)]
    assert db.get(BackgroundTask, task.id) is not None

    report_root = root + f"/reports/{shared_report.id}"
    client.post(report_root + f"/statement-items/{statement.id}/review", headers=admin_headers, json={
        "review_status": "APPROVED",
    }).raise_for_status()
    audit = client.get(report_root + "/statement-audits", headers=admin_headers).raise_for_status().json()
    assert audit[0]["user_id"] == str(admin.id)
    assert audit[0]["before"]["review_status"] == "PENDING_REVIEW"
    assert audit[0]["after"]["review_status"] == "APPROVED"


@pytest.mark.parametrize("first_status, second_status, expected_status", [(503, 200, 200), (503, 503, 503), (504, 503, 503)])
def test_chat_retries_transient_gemini_with_configured_fallback(api, monkeypatch, first_status, second_status, expected_status):
    client, db, _, owner, _, _, _, private = api
    source = report(db, private, 2025)
    db.add(DocumentChunk(report_id=source.id, chunk_index=0, content="Net revenue 1200 VND"))
    db.commit()
    calls = []
    statuses = iter((first_status, second_status))

    class FakeGemini:
        def __init__(self, **kwargs):
            self.models = self
            assert kwargs["http_options"].timeout <= 16_000
            assert kwargs["http_options"].retry_options.attempts == 1

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def generate_content(self, *, model, **kwargs):
            calls.append(model)
            status = next(statuses)
            if status != 200:
                raise ServerError(status, {"error": {"message": "unavailable"}})
            return SimpleNamespace(text='{"answer":"Revenue was 1200 VND [1].","citations":[1]}')

    monkeypatch.setenv("GEMINI_API_KEY", "fixture-key")
    monkeypatch.setenv("GEMINI_CHAT_MODEL", "primary")
    monkeypatch.setenv("GEMINI_CHAT_FALLBACK_MODEL", "fallback")
    monkeypatch.setattr(chat.genai, "Client", FakeGemini)
    monkeypatch.setattr(chat, "sleep", lambda _: None)
    url = f"/api/v1/analytics/{private.id}"
    response = client.post(url + "/questions", headers=auth(owner), json={"text": "What was net revenue?"})
    assert response.status_code == expected_status
    assert calls == ["primary", "fallback"]
    chats = client.get(url + "/chats", headers=auth(owner)).raise_for_status().json()
    if expected_status == 200:
        assert response.json()["citations"][0]["report_id"] == str(source.id)
        assert len(chats) == 1
    else:
        assert chats == []


def test_chat_answers_profit_question_from_approved_annual_data_without_gemini(api, monkeypatch):
    client, db, _, owner, other, _, _, private = api
    for year, profit, cost in [(2024, 300, -800), (2025, 280, -900)]:
        source = report(db, private, year)
        item(db, source, profit, code="CONSOLIDATED_NET_INCOME", label="Lợi nhuận sau thuế thu nhập doanh nghiệp")
        item(db, source, cost, code="COST_OF_GOODS_SOLD", label="Giá vốn hàng bán")
        item(db, source, -100 * (year - 2023), code="INTEREST_EXPENSE", label="Chi phí lãi vay", review="PENDING_REVIEW")
        db.add(DocumentChunk(
            report_id=source.id, chunk_index=0, page_start=11, page_end=11,
            content=f"Lợi nhuận sau thuế {profit}, giá vốn hàng bán {cost}",
        ))
    db.commit()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    url = f"/api/v1/analytics/{private.id}/questions"
    payload = {"text": "Khoản mục nào đang kéo giảm lợi nhuận?"}
    answer = client.post(url, headers=auth(owner), json=payload).raise_for_status().json()
    assert "giảm 20 VND" in answer["answer"]
    assert "Giá vốn hàng bán tăng 100 VND" in answer["answer"]
    assert "Chi phí lãi vay" not in answer["answer"]
    assert [row["period_end"] for row in answer["citations"]] == ["2024-12-31", "2025-12-31"]
    assert client.post(url, headers=auth(other), json=payload).status_code == 404


def test_vnstock_import_enters_shared_review_without_pdf_and_feeds_analytics(api, monkeypatch):
    from app.services import vnstock_sync_service
    from app.services.forecast_service import approved_observations
    from app.workers.job_worker import run_one_job

    client, db, admin, owner, _, company, _, _ = api
    company.ticker_symbol = "HPG"
    db.commit()
    admin_headers = auth(admin)
    root = "/api/v1/admin"
    client.put(root + "/sources/vnstock", headers=admin_headers,
               json={"name": "Vnstock / FHSC"}).raise_for_status()

    class Table:
        columns = ("period", "id", "name", "unit", "value", "line_code")
        empty = False

        def __init__(self, identifier, name, code, value):
            self.row = dict(zip(self.columns, ("2025", identifier, name, "VNĐ", value, code)))

        def to_dict(self, orient):
            return [self.row, {**self.row, "period": "2025-Q4"}, {**self.row, "period": "2024"}]

    class FundamentalFixture:
        def balance_sheet(self, **kwargs):
            assert kwargs["source"] == "fhsc" and kwargs["compat"] == "v5"
            return Table("BS_TOTAL_ASSETS", "Tổng cộng tài sản", "270", 2500)

        def income_statement(self, **kwargs):
            return Table("IS_NET_REVENUE", "Doanh thu thuần", "10", 1500)

        def cash_flow(self, **kwargs):
            return Table("CF_NET_CASH_FLOWS_FROM_OPERATING_ACTIVITIES",
                         "Lưu chuyển tiền thuần từ hoạt động kinh doanh", "20", -10)

    monkeypatch.setattr(vnstock_sync_service, "_financial_client", lambda ticker: FundamentalFixture())
    sync_path = f"{root}/companies/{company.id}/sync"
    payload = {"source_code": "VNSTOCK", "fiscal_year": 2025}
    assert client.post(sync_path, headers=auth(owner), json=payload).status_code == 403
    assert client.post(sync_path, headers=admin_headers, json=payload).status_code == 422
    payload["confirmed_consolidated_calendar_year"] = True
    session = sessionmaker(db.get_bind(), expire_on_commit=False)
    for _ in range(2):
        assert client.post(sync_path, headers=admin_headers, json=payload).status_code == 202
        assert run_one_job(session_factory=session)
    db.expire_all()
    reports = list(db.scalars(select(FinancialReport).where(FinancialReport.company_profile_id == company.id)))
    assert {(row.report_type, row.fiscal_year) for row in reports} == {("ANNUAL", 2025), ("QUARTERLY", 2025)}
    assert all(not row.has_pdf for row in reports)
    annual = next(row for row in reports if row.report_type == "ANNUAL")
    reviews = f"{root}/reports/{annual.id}/statement-items"
    items = client.get(reviews, headers=admin_headers).raise_for_status().json()
    assert len(items) == 3
    assert {item["review_status"] for item in items} == {"PENDING_REVIEW"}
    for item in items:
        client.post(f"{reviews}/{item['id']}/review", headers=admin_headers,
                    json={"review_status": "APPROVED"}).raise_for_status()
    db.refresh(annual)
    assert annual.status == "COMPLETED"
    client.post(f"{root}/reports/{annual.id}/metrics", headers=admin_headers).raise_for_status()
    observation = approved_observations(db, company.id, "ANNUAL", "NET_REVENUE")[2025]
    assert observation.source_code == "VNSTOCK" and observation.value == 1500 and observation.source_page is None
    assert sorted(db.scalars(select(SyncRun.records_accepted))) == [0, 2]

def test_vnstock_batch_is_admin_only_deduplicated_and_shared_only(api):
    client, db, admin, owner, _, first, second, private = api
    first.ticker_symbol = "HPG"
    second.ticker_symbol = "FPT"
    private.ticker_symbol = "VNM"
    db.commit()
    root = "/api/v1/admin"
    path = root + "/companies/sync-vnstock"
    headers = auth(admin)
    payload = {
        "company_ids": [str(first.id), str(second.id), str(first.id)],
        "fiscal_year": 2025, "confirmed_consolidated_calendar_year": True,
    }
    assert client.post(path, headers=auth(owner), json=payload).status_code == 403
    assert client.post(path, headers=headers, json=payload).status_code == 409
    client.put(root + "/sources/vnstock", headers=headers, json={"name": "Vnstock / FHSC"}).raise_for_status()
    mixed = {**payload, "company_ids": [str(first.id), str(private.id)]}
    assert client.post(path, headers=headers, json=mixed).status_code == 404
    assert list(db.scalars(select(BackgroundTask))) == []
    assert client.post(path, headers=headers, json=payload).raise_for_status().json() == {"queued": 2, "already_queued": 0}
    assert client.post(path, headers=headers, json=payload).raise_for_status().json() == {"queued": 0, "already_queued": 2}
    first_again = client.post(root + f"/companies/{first.id}/sync", headers=headers, json={
        "fiscal_year": 2025, "source_code": "VNSTOCK", "confirmed_consolidated_calendar_year": True,
    }).raise_for_status().json()
    tasks = list(db.scalars(select(BackgroundTask)))
    assert len(tasks) == 2
    assert {task.company_profile_id for task in tasks} == {first.id, second.id}
    assert first_again["id"] == str(next(task.id for task in tasks if task.company_profile_id == first.id))

@pytest.mark.parametrize("available", [True, False])
def test_vnstock_import_by_ticker_creates_shared_profile_only_with_data(api, monkeypatch, available):
    from app.services import vnstock_sync_service
    from app.workers.job_worker import run_one_job

    client, db, admin, owner, _, _, _, private = api
    private.ticker_symbol = "FPT"
    db.commit()
    root = "/api/v1/admin"
    headers = auth(admin)
    client.put(root + "/sources/vnstock", headers=headers, json={"name": "Vnstock"}).raise_for_status()
    payload = {
        "ticker_symbol": "FPT", "fiscal_year": 2025, "confirmed_consolidated_calendar_year": True,
    }
    url = root + "/companies/import-vnstock"
    assert client.post(url, headers=auth(owner), json=payload).status_code == 403
    first = client.post(url, headers=headers, json=payload).raise_for_status().json()
    second = client.post(url, headers=headers, json=payload).raise_for_status().json()
    assert first["id"] == second["id"] and second["already_queued"]
    tasks = client.get(root + "/background-tasks?shared_only=true", headers=headers).raise_for_status().json()
    assert tasks[0]["ticker_symbol"] == "FPT" and tasks[0]["company_profile_id"] is None

    def table(**kwargs):
        return SimpleNamespace(
            empty=not available,
            columns=["period", "id", "name", "unit", "value", "line_code"],
            to_dict=lambda **kwargs: [{
                "period": "2025", "id": "IS_NET_REVENUE", "name": "Doanh thu thuần",
                "unit": "VND", "value": 1200, "line_code": "10",
            }],
        )

    client_stub = SimpleNamespace(
        income_statement=table, balance_sheet=lambda **kwargs: SimpleNamespace(empty=True),
        cash_flow=lambda **kwargs: SimpleNamespace(empty=True),
    )
    monkeypatch.setattr(vnstock_sync_service, "_financial_client", lambda ticker: client_stub)
    looked_up = []
    def lookup(ticker):
        looked_up.append(ticker)
        return "Công ty Cổ phần FPT"
    monkeypatch.setattr(vnstock_sync_service, "_lookup_company_name", lookup)
    assert run_one_job(session_factory=sessionmaker(db.get_bind(), expire_on_commit=False))
    db.expire_all()
    assert db.get(CompanyProfile, private.id).scope == "PRIVATE"
    profile = vnstock_sync_service.find_shared_company(db, "FPT")
    if available:
        assert looked_up == ["FPT"] and profile is not None
        assert profile.name == "Công ty Cổ phần FPT" and profile.id != private.id
        imported = db.scalar(select(FinancialReport).where(FinancialReport.company_profile_id == profile.id))
        assert imported.status == "REVIEW_REQUIRED"
        assert db.scalar(select(BackgroundTask).where(BackgroundTask.ticker_symbol == "FPT")).company_profile_id == profile.id
        again = client.post(url, headers=headers, json=payload).raise_for_status().json()
        assert again["id"] != first["id"]
        assert run_one_job(session_factory=sessionmaker(db.get_bind(), expire_on_commit=False))
        assert len(list(db.scalars(select(CompanyProfile).where(
            CompanyProfile.scope == "SHARED", CompanyProfile.ticker_symbol == "FPT",
        )))) == 1
        assert looked_up == ["FPT"]
    else:
        assert looked_up == [] and profile is None

def test_vnstock_missing_credential_fails_after_one_attempt(api, monkeypatch):
    from app.services import vnstock_sync_service
    from app.workers.job_worker import run_one_job

    client, db, admin, _, _, _, _, _ = api
    headers = auth(admin)
    root = "/api/v1/admin"
    client.put(root + "/sources/vnstock", headers=headers, json={"name": "Vnstock"}).raise_for_status()
    result = client.post(root + "/companies/import-vnstock", headers=headers, json={
        "ticker_symbol": "VNM", "fiscal_year": 2024, "confirmed_consolidated_calendar_year": True,
    }).raise_for_status().json()

    class MissingCredential(Exception):
        code = "VNSTOCK_CREDENTIAL_MISSING"

    def fail(**kwargs):
        raise MissingCredential("details that should not be saved")

    monkeypatch.setattr(vnstock_sync_service, "_financial_client", lambda ticker: SimpleNamespace(balance_sheet=fail))
    session = sessionmaker(db.get_bind(), expire_on_commit=False)
    assert run_one_job(session_factory=session)
    assert not run_one_job(session_factory=session)
    row = next(row for row in db.scalars(select(BackgroundTask)) if str(row.id) == result["id"])
    assert row.status == "FAILED" and row.attempt_count == 1
    assert row.last_error == vnstock_sync_service.MISSING_FHSC_KEY
    assert vnstock_sync_service.find_shared_company(db, "VNM") is None
