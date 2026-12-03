from pathlib import Path

import pypdfium2 as pdfium

from app.services.pdf_quality_service import inspect_financial_pdf


def _write_searchable_pdf(path: Path) -> None:
    """Tạo PDF 3 trang có lớp chữ để kiểm tra nhánh trích xuất trực tiếp."""

    pages = [
        [
            "CONG TY CO PHAN TAP DOAN XAY DUNG HOA BINH HBC",
            "BAO CAO TAI CHINH HOP NHAT",
            "QUY I 2026",
        ],
        [
            "BAO CAO TINH HINH TAI CHINH HOP NHAT",
            "BAO CAO KET QUA HOAT DONG KINH DOANH HOP NHAT",
        ],
        [
            "BAO CAO LUU CHUYEN TIEN TE HOP NHAT",
        ],
    ]

    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # Sẽ được điền danh sách các trang.
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    page_object_ids: list[int] = []

    for lines in pages:
        page_object_id = len(objects) + 1
        content_object_id = page_object_id + 1
        page_object_ids.append(page_object_id)

        page_object = (
            f"<< /Type /Page /Parent 2 0 R "
            f"/MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {content_object_id} 0 R >>"
        ).encode("ascii")

        content_lines = [
            b"BT",
            b"/F1 14 Tf",
            b"50 740 Td",
        ]
        for index, line in enumerate(lines):
            safe_line = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            content_lines.append(f"({safe_line}) Tj".encode("ascii"))
            if index < len(lines) - 1:
                content_lines.append(b"0 -24 Td")
        content_lines.append(b"ET")

        # Comment hợp lệ để PDF mẫu vượt ngưỡng kích thước tối thiểu
        # của hàm kiểm định; nó không hiển thị thành nội dung trang.
        content = b"\n".join(content_lines) + b"\n%" + b"A" * 4000 + b"\n"
        content_object = (
            f"<< /Length {len(content)} >>\nstream\n".encode("ascii")
            + content
            + b"endstream"
        )

        objects.extend([page_object, content_object])

    kids = " ".join(f"{object_id} 0 R" for object_id in page_object_ids)
    objects[1] = (
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_object_ids)} >>"
    ).encode("ascii")

    pdf_bytes = bytearray(b"%PDF-1.4\n")
    offsets = [0]

    for object_id, obj in enumerate(objects, start=1):
        offsets.append(len(pdf_bytes))
        pdf_bytes.extend(f"{object_id} 0 obj\n".encode("ascii"))
        pdf_bytes.extend(obj)
        pdf_bytes.extend(b"\nendobj\n")

    xref_offset = len(pdf_bytes)
    pdf_bytes.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    pdf_bytes.extend(b"0000000000 65535 f \n")

    for offset in offsets[1:]:
        pdf_bytes.extend(f"{offset:010d} 00000 n \n".encode("ascii"))

    pdf_bytes.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )

    path.write_bytes(pdf_bytes)


def test_searchable_financial_pdf_uses_native_text(tmp_path: Path) -> None:
    pdf_path = tmp_path / "searchable_financial_report.pdf"
    _write_searchable_pdf(pdf_path)

    result = inspect_financial_pdf(
        pdf_path,
        company_markers=("hoa binh", "hbc"),
        period_markers=("Quý I 2026",),
    )

    assert result.accepted, result.issues
    assert result.extraction_mode == "TEXT"
    assert result.page_count == 3
    assert result.native_text_pages == 3
    assert result.ocr_pages == 0

    # Xác nhận chính PDFium đọc được lớp chữ của PDF mẫu.
    document = pdfium.PdfDocument(str(pdf_path))
    assert all(
        document[index].get_textpage().get_text_range().strip()
        for index in range(len(document))
    )