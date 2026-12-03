from pathlib import Path

import pytest

from app.services import file_storage


def test_save_shared_pdf_stores_file_and_returns_storage_key(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(file_storage, "SHARED_STORAGE_DIR", tmp_path)

    content = b"%PDF-1.7\nsample test content"

    storage_key, original_filename = file_storage.save_shared_pdf(
        content,
        r"..\annual-report.pdf",
    )

    stored_path = tmp_path / Path(storage_key).name

    assert storage_key.startswith(
        f"{file_storage.SHARED_STORAGE_KEY_PREFIX}/"
    )
    assert original_filename == "annual-report.pdf"
    assert stored_path.read_bytes() == content


def test_save_shared_pdf_rejects_non_pdf_content(tmp_path, monkeypatch):
    monkeypatch.setattr(file_storage, "SHARED_STORAGE_DIR", tmp_path)

    with pytest.raises(ValueError, match="not a valid PDF"):
        file_storage.save_shared_pdf(
            b"This is not a PDF",
            "report.pdf",
        )


def test_save_shared_pdf_rejects_non_pdf_filename(tmp_path, monkeypatch):
    monkeypatch.setattr(file_storage, "SHARED_STORAGE_DIR", tmp_path)

    with pytest.raises(ValueError, match="Only PDF files"):
        file_storage.save_shared_pdf(
            b"%PDF-1.7\nsample",
            "report.txt",
        )

def test_save_shared_pdf_accepts_report_above_private_upload_limit(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(file_storage, "SHARED_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(
        file_storage,
        "MAX_SHARED_PDF_BYTES",
        file_storage.MAX_UPLOAD_BYTES + 1024,
    )
    prefix = b"%PDF-1.7\n"
    content = prefix + (
        b"x" * (file_storage.MAX_UPLOAD_BYTES - len(prefix) + 1)
    )

    storage_key, _ = file_storage.save_shared_pdf(
        content,
        "large-report.pdf",
    )

    assert (tmp_path / Path(storage_key).name).read_bytes() == content


def test_save_shared_pdf_rejects_above_shared_report_limit(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(file_storage, "SHARED_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(file_storage, "MAX_SHARED_PDF_BYTES", 32)
    content = b"%PDF-1.7\n" + (b"x" * 40)

    with pytest.raises(ValueError, match="50 MB shared-report limit"):
        file_storage.save_shared_pdf(
            content,
            "too-large-report.pdf",
        )
