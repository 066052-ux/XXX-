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


class WeComProcessEventRequest(BaseModel):
    due_at: datetime
    task_title: str = "跟进企业微信新增客户"
    task_description: str | None = "企业微信客户联系事件已关联 CRM。请人工确认客户需求并完成首次跟进。"
    priority: str = "normal"


class WeComProcessEventResponse(BaseModel):
    event_id: UUID
    interaction_id: UUID
    task_id: UUID
    customer_id: UUID
    status: str
