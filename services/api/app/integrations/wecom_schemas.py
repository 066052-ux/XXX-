from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict


class WeComEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    event_type: str
    change_type: str | None
    received_at: datetime
    processing_status: str


class WeComLinkRequest(BaseModel):
    customer_id: UUID


class WeComLinkResponse(BaseModel):
    event_id: UUID
    customer_id: UUID
    linked: bool
