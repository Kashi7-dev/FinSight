import shutil
from contextlib import nullcontext
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import get_current_user
from app.api.v1 import chat
from app.core.security import create_access_token
from app.db.base import Base
from app.db.dependencies import get_db
from app.main import app
from app.models.background_task import BackgroundTask
from app.models.user import User
from app.services import file_storage, ocr_service, report_processor
from app.workers.job_worker import run_one_job


def _report_lines(year, revenue):
    def money(value):
        return f"{value:,}".replace(",", ".")

    definitions = [
        ("CONSOLIDATED BALANCE SHEET", [
            ("Current assets", "100", 100000, 90000),
            ("Total assets", "270", 250000, 220000),
            ("Total liabilities", "300", 100000, 90000),
            ("Total equity", "400", 150000, 130000),
        ]),
        ("INCOME STATEMENT", [
            ("Net revenue", "10", revenue, revenue - 20000),
            ("Gross profit", "20", 40000, 32000),
            ("Profit after tax", "60", 25000, 21000),
        ]),
        ("CASH FLOW STATEMENT", [
            ("Net cash flows from operating activities", "20", 45000, 38000),
            ("Capital expenditure", "21", -18000, -12000),
        ]),
    ]
    for title, data in definitions:
        rows = [
            [(35, title)],
            [(35, "Unit: VND")],
            [(35, "Item"), (330, "Code"), (405, f"31/12/{year}"), (505, f"31/12/{year - 1}")],
        ]
        rows.extend([
            [(35, label), (330, code), (405, money(current)), (505, money(previous))]
            for label, code, current, previous in data
        ])
        yield rows


def make_pdf(year, revenue, *, scan):
    rows_by_page = list(_report_lines(year, revenue))
    output = BytesIO()
    if scan:
        if not shutil.which(ocr_service.pytesseract.pytesseract.tesseract_cmd):
            pytest.skip("Tesseract is unavailable")
        if not {"vie", "eng"}.issubset(set(ocr_service.pytesseract.get_languages())):
            pytest.skip("Tesseract needs vie and eng")
        font = ImageFont.truetype("DejaVuSans.ttf", 25) if shutil.which("fc-list") else ImageFont.truetype("arial.ttf", 25)
        images = []
        try:
            for rows in rows_by_page:
                image = Image.new("RGB", (1200, 700), "white")
                images.append(image)
                draw = ImageDraw.Draw(image)
                for index, row in enumerate(rows):
                    for x, text in row:
                        draw.text((x * 2, 60 + 45 * index), text, font=font, fill="black")
            images[0].save(output, "PDF", resolution=144, save_all=True, append_images=images[1:])
        finally:
            for image in images:
                image.close()
    else:
        writer = PdfWriter()
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        for rows in rows_by_page:
            page = writer.add_blank_page(600, 400)
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
            })
            instructions = "\n".join(
                f"BT /F1 12 Tf 1 0 0 1 {x} {370 - index * 23} Tm ({text}) Tj ET"
                for index, row in enumerate(rows) for x, text in row
            )
            stream = DecodedStreamObject()
            stream.set_data(instructions.encode("ascii"))
            page.replace_contents(stream)
        writer.write(output)
    return output.getvalue()


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        owner = User()
        db.add(owner)
        db.commit()
    def get_test_db():
        with factory() as db:
            yield db
    monkeypatch.setitem(app.dependency_overrides, get_db, get_test_db)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: owner)
    monkeypatch.setattr(file_storage, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(report_processor, "PRIVATE_REPORTS_DIR", tmp_path)
    monkeypatch.setattr(report_processor, "SessionLocal", factory)
    monkeypatch.setenv("FINSIGHT_PDF_EXTRACTION_MODE", "auto")
    def forbidden(*args, **kwargs):
        pytest.fail("Recognized statements should be processed locally")
    monkeypatch.setattr(report_processor, "extract_financial_items_from_pdf", forbidden)
    with TestClient(app) as client:
        token, _ = create_access_token(str(owner.id))
        client.headers["Authorization"] = f"Bearer {token}"
        company = client.post("/api/v1/my/companies/", json={"name": "PDF workflow"}).raise_for_status().json()
        yield client, company["id"], factory
    engine.dispose()


def _upload(client, company, year, content, filename="report.pdf"):
    return client.post(
        f"/api/v1/my/companies/{company}/reports",
        files={"file": (filename, content, "application/pdf")},
        data={"fiscal_year": year, "report_type": "ANNUAL", "statement_scope": "CONSOLIDATED",
              "currency": "VND", "period_start": f"{year}-01-01", "period_end": f"{year}-12-31"},
    )


@pytest.mark.parametrize("scan", [False, True], ids=["native-text", "real-ocr"])
def test_private_pdf_through_review_metrics_chart_forecast_and_qa(workspace, monkeypatch, scan):
    client, company, factory = workspace
    analytics = f"/api/v1/analytics/{company}"
    current_metric = report_id = None
    for year, revenue in [(2023, 100000), (2024, 120000), (2025, 140000)]:
        content = make_pdf(year, revenue, scan=scan and year == 2025)
        response = _upload(client, company, year, content)
        assert response.status_code == 202, response.text
        report_id = response.json()["report_id"]
        root = f"/api/v1/my/companies/{company}/reports/{report_id}"
        assert run_one_job(factory)
        progress = client.get(root).raise_for_status().json()
        assert progress["report_status"] == "REVIEW_REQUIRED", progress
        rows = client.get(f"{root}/statement-items").raise_for_status().json()
        revenue_row = next(
            row for row in rows if row["normalized_code"] == "NET_REVENUE" and row["period_end"] == f"{year}-12-31"
        )
        assert Decimal(revenue_row["value"]) == revenue
        assert revenue_row["source_page"] == 2
        assert all(row["review_status"] == "PENDING_REVIEW" for row in rows)
        if year == 2025:
            corrected = client.patch(
                f"{root}/statement-items/{revenue_row['id']}", json={"value": "141000", "value_status": "PRESENT"},
            ).raise_for_status().json()
            assert Decimal(corrected["value"]) == 141000
            assert corrected["review_status"] == "PENDING_REVIEW"
            extra = client.post(f"{root}/statement-items", json={
                "statement_type": "CASH_FLOW", "period_end": "2025-12-31",
                "raw_label": "Other cash flow", "unit": "VND", "value": "197",
            }).raise_for_status().json()
            assert extra["review_status"] == "PENDING_REVIEW"
            rows.append(extra)
        for item in rows:
            decision = client.post(f"{root}/statement-items/{item['id']}/review", json={"review_status": "APPROVED"})
            assert decision.status_code == 200, decision.text
        results = client.post(f"{root}/metrics").raise_for_status().json()
        current_metric = next(item for item in results if item["metric_code"] == "GROSS_PROFIT_MARGIN" and item["period_end"] == f"{year}-12-31")
        assert current_metric["result_status"] == "CALCULATED"
        assert Decimal(current_metric["value"]) == pytest.approx(Decimal(40000) / Decimal(141000 if year == 2025 else revenue) * 100, abs=Decimal("0.000001"))

    history = client.get(f"{analytics}/statements/NET_REVENUE", params={"frequency": "ANNUAL"}).raise_for_status().json()
    assert [Decimal(row["value"]) for row in history] == [100000, 120000, 141000]
    forecast = client.post(f"{analytics}/forecasts", params={"horizon_periods": 2}).raise_for_status().json()
    assert [Decimal(point["predicted_value"]) for point in forecast["points"]] == [161500, 182000]

    monkeypatch.setenv("GEMINI_API_KEY", "qa-test-only")
    def generate(**arguments):
        assert "GROSS_PROFIT_MARGIN" in arguments["contents"]
        assert "161500" in arguments["contents"]
        assert "Page: 2" in arguments["contents"]
        return SimpleNamespace(text='{"answer":"Revenue is sourced from the report [1].","citations":[1]}')
    monkeypatch.setattr(chat.genai, "Client", lambda **kwargs: nullcontext(
        SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    ))
    response = client.post(f"{analytics}/questions", json={
        "text": "Net revenue", "report_id": report_id, "metric_result_id": current_metric["id"],
        "forecast_run_id": forecast["run"]["id"],
    })
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["citations"][0]["page"] == 2
    assert {row["kind"] for row in answer["analysis_sources"]} == {"METRIC_RESULT", "FORECAST"}


def _encrypted_pdf():
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.encrypt("not-for-worker")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.mark.parametrize("payload,reason", [
    (b"%PDF-1.7\ninvalid parts", "PDF không đọc được"),
    (_encrypted_pdf(), "mật khẩu"),
], ids=["corrupt", "encrypted"])
def test_unreadable_pdf_fails_once_and_can_be_retried(workspace, payload, reason):
    client, company, factory = workspace
    response = _upload(client, company, 2025, payload)
    assert response.status_code == 202, response.text
    report_id = response.json()["report_id"]
    assert run_one_job(factory)
    assert not run_one_job(factory)
    with factory() as db:
        task = db.scalar(select(BackgroundTask))
        assert task.status == "FAILED" and task.attempt_count == 1
    root = f"/api/v1/my/companies/{company}/reports/{report_id}"
    progress = client.get(root).raise_for_status().json()
    assert progress["report_status"] == "FAILED"
    assert reason in progress["error_message"]
    assert client.get(f"{root}/statement-items").raise_for_status().json() == []
    assert client.post(f"{root}/retry").status_code == 202


def test_missing_pdf_file_fails_without_additional_attempts(workspace):
    client, company, factory = workspace
    response = _upload(client, company, 2025, make_pdf(2025, 140000, scan=False))
    assert response.status_code == 202, response.text
    report_id = response.json()["report_id"]
    for pdf in file_storage.STORAGE_DIR.glob("*.pdf"):
        pdf.unlink()
    assert run_one_job(factory)
    assert not run_one_job(factory)
    progress = client.get(f"/api/v1/my/companies/{company}/reports/{report_id}").raise_for_status().json()
    assert progress["report_status"] == "FAILED"
    assert "Không tìm thấy tệp PDF" in progress["error_message"]


def test_non_pdf_rejected_before_queue(workspace):
    client, company, factory = workspace
    response = _upload(client, company, 2025, b"not a PDF")
    assert response.status_code == 400, response.text
    with factory() as db:
        assert db.scalar(select(BackgroundTask.id)) is None


def test_valid_pdf_with_no_table_goes_to_clear_failure(workspace):
    client, company, factory = workspace
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    buffer = BytesIO()
    writer.write(buffer)
    response = _upload(client, company, 2025, buffer.getvalue())
    assert response.status_code == 202
    assert run_one_job(factory)
    progress = client.get(
        f"/api/v1/my/companies/{company}/reports/{response.json()['report_id']}"
    ).raise_for_status().json()
    assert progress["report_status"] == "FAILED"
    assert progress["error_message"]
