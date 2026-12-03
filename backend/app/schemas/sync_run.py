from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class SyncRunResponse(BaseModel):
    id: UUID
    data_source_id: UUID
    status: str
    records_fetched: int
    records_accepted: int
    records_rejected: int
    duplicate_records: int = 0
    source_code: str | None = None
    started_at: datetime
    finished_at: datetime | None
    error_message: str | None

    model_config = ConfigDict(from_attributes=True)