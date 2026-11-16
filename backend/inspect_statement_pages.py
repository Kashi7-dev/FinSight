import json
from collections import defaultdict
from uuid import UUID

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.document_chunk import DocumentChunk
from app.services.statement_page_detector import (
    detect_financial_statement_pages,
)


REPORT_ID = UUID("29a0ca04-efae-4560-ae70-8c2330501194")

db = SessionLocal()

try:
    chunks = db.scalars(
        select(DocumentChunk)
        .where(DocumentChunk.report_id == REPORT_ID)
        .order_by(DocumentChunk.chunk_index)
    ).all()

    text_parts_by_page: dict[int, list[str]] = defaultdict(list)

    for chunk in chunks:
        if chunk.page_start is not None:
            text_parts_by_page[chunk.page_start].append(chunk.content)

    pages = [
        {
            "page_number": page_number,
            "text": "\n".join(text_parts),
        }
        for page_number, text_parts in sorted(text_parts_by_page.items())
    ]

    detected_pages = detect_financial_statement_pages(pages)

    print(json.dumps(detected_pages, ensure_ascii=False, indent=2))

finally:
    db.close()