import json
from contextlib import nullcontext
from types import SimpleNamespace

import httpx
import pytest
from google.genai._interactions import APIStatusError, APITimeoutError
from pypdf import PdfWriter

from app.services import llm_extraction_service as service


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 429, 503, 504, None])
def test_gemini_bounds_sdk_retries_and_preserves_failure_reason(tmp_path, monkeypatch, status):
    path = tmp_path / "synthetic.pdf"
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.write(path)
    request = httpx.Request("POST", "https://example.invalid/interactions")
    monkeypatch.setenv("GEMINI_API_KEY", "test-only")

    def create(**options):
        assert options["timeout"] == service.GEMINI_REQUEST_TIMEOUT_SECONDS
        assert options["store"] is False
        if status is None:
            raise APITimeoutError(request)
        response = httpx.Response(status, request=request)
        raise APIStatusError("provider-only response", response=response, body=None)

    def client(*, api_key, http_options):
        assert http_options.retry_options.attempts == 1
        assert http_options.timeout == service.GEMINI_REQUEST_TIMEOUT_SECONDS * 1000
        return nullcontext(SimpleNamespace(interactions=SimpleNamespace(create=create)))

    monkeypatch.setattr(service.genai, "Client", client)
    with pytest.raises(service.GeminiExtractionError) as failure:
        service.extract_financial_items_from_pdf(path, [1])

    assert failure.value.status_code == status
    assert "provider-only" not in str(failure.value)
    assert (f"HTTP {status}" if status else "Hết thời gian chờ") in str(failure.value)


@pytest.mark.parametrize(("output", "message"), [
    (None, "kết quả trích xuất trống"),
    ("not json", "sai định dạng"),
    (json.dumps({"items": [{
        "statement_type": "BALANCE_SHEET", "period_end": "2025-12-31", "raw_label": "Total assets",
        "value": "1000", "unit": "VND", "value_status": "PRESENT", "source_page": 9, "evidence": "Total assets",
    }]}), "trang, loại bảng hoặc giá trị không hợp lệ"),
])
def test_gemini_rejects_empty_malformed_or_uncited_results(tmp_path, monkeypatch, output, message):
    path = tmp_path / "synthetic.pdf"
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.write(path)
    monkeypatch.setenv("GEMINI_API_KEY", "test-only")
    monkeypatch.setattr(service.genai, "Client", lambda **kwargs: nullcontext(
        SimpleNamespace(interactions=SimpleNamespace(
            create=lambda **options: SimpleNamespace(output_text=output)
        ))
    ))

    with pytest.raises(service.GeminiExtractionError, match=message):
        service.extract_financial_items_from_pdf(path, [1], expected_statement_type="BALANCE_SHEET")
