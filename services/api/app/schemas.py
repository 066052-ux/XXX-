from datetime import datetime
from typing import Literal
from uuid import UUID

CustomerStage = Literal["new", "contacted", "qualified", "test_drive", "quoted", "negotiating", "won", "lost"]

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LoginRequest(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=256)
    organization_slug: str = Field(min_length=1, max_length=80)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class CustomerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    preferred_model: str | None = Field(default=None, max_length=120)
    budget_note: str | None = Field(default=None, max_length=500)
    purchase_timeline: str | None = Field(default=None, max_length=120)
    stage: CustomerStage = "new"
    notes: str | None = None


class CustomerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    preferred_model: str | None = Field(default=None, max_length=120)
    budget_note: str | None = Field(default=None, max_length=500)
    purchase_timeline: str | None = Field(default=None, max_length=120)
    stage: CustomerStage | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def reject_null_required_fields(self):
        for field in ("name", "stage"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class CustomerStageTransitionRequest(BaseModel):
    stage: CustomerStage


class CustomerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    phone: str | None
    preferred_model: str | None
    budget_note: str | None
    purchase_timeline: str | None
    stage: str
    notes: str | None
    owner_user_id: UUID
    created_at: datetime
    updated_at: datetime


class InteractionCreate(BaseModel):
    channel: Literal["phone", "wechat", "visit", "test_drive", "email", "other"]
    direction: Literal["inbound", "outbound", "internal"]
    summary: str = Field(min_length=1, max_length=5000)
    occurred_at: datetime
    external_event_id: str | None = Field(default=None, max_length=160)


class FollowUpResultCreate(BaseModel):
    channel: Literal["phone", "wechat", "visit", "test_drive", "email", "other"] = "wechat"
    direction: Literal["inbound", "outbound"]
    outcome: Literal[
        "connected", "no_answer", "interested", "test_drive_booked",
        "objection", "quoted", "negotiating", "won", "lost", "opt_out"
    ]
    summary: str = Field(min_length=1, max_length=5000)
    occurred_at: datetime
    task_id: UUID | None = None
    next_stage: CustomerStage | None = None
    next_task_title: str | None = Field(default=None, min_length=1, max_length=160)
    next_task_due_at: datetime | None = None
    next_task_priority: Literal["low", "normal", "high", "urgent"] = "normal"

    @model_validator(mode="after")
    def validate_next_task_pair(self):
        if (self.next_task_title is None) != (self.next_task_due_at is None):
            raise ValueError("next_task_title and next_task_due_at must be provided together")
        return self


class FollowUpResultResponse(BaseModel):
    customer_id: UUID
    interaction_id: UUID
    outcome: str
    customer_stage: CustomerStage
    completed_task_id: UUID | None
    next_task_id: UUID | None
    recorded_at: datetime


class InteractionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    customer_id: UUID
    owner_user_id: UUID
    channel: str
    direction: str
    summary: str
    occurred_at: datetime
    external_event_id: str | None
    created_at: datetime


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    description: str | None = None
    due_at: datetime
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    assignee_user_id: UUID | None = None


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = None
    due_at: datetime | None = None
    status: Literal["open", "in_progress", "completed", "cancelled"] | None = None
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    assignee_user_id: UUID | None = None

    @model_validator(mode="after")
    def reject_null_required_fields(self):
        for field in ("title", "due_at", "status", "priority"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class TaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    customer_id: UUID
    assignee_user_id: UUID
    created_by_user_id: UUID
    title: str
    description: str | None
    due_at: datetime
    status: str
    priority: str
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CustomerIntelligenceFact(BaseModel):
    field: str
    value: str
    source: str


class CustomerIntelligenceAction(BaseModel):
    priority: Literal["high", "normal", "low"]
    action: str
    reason: str


class CustomerIntelligenceResponse(BaseModel):
    customer_id: UUID
    stage: str
    facts: list[CustomerIntelligenceFact]
    unknowns: list[str]
    next_actions: list[CustomerIntelligenceAction]
    last_interaction_at: datetime | None
    analysis_mode: str
    conversion_probability: None = None
    limitations: list[str]
    generated_at: datetime



class ConversationAnalysisRequest(BaseModel):
    conversation_text: str = Field(min_length=2, max_length=12000)
    channel: Literal["wechat", "phone", "visit", "email", "other"] = "wechat"


class ConversationEvidence(BaseModel):
    category: str
    evidence: str
    interpretation: str
    confidence: Literal["explicit"] = "explicit"


class ConversationAnalysisResponse(BaseModel):
    customer_id: UUID
    customer_stage: CustomerStage
    recommended_next_step: str
    channel: str
    evidence: list[ConversationEvidence]
    objections: list[str]
    unknowns: list[str]
    recommended_questions: list[str]
    reply_draft: str
    follow_up_suggestion: str
    analysis_mode: str
    persisted: bool = False
    limitations: list[str]


class ProductKnowledgeCreate(BaseModel):
    model_name: str = Field(min_length=1, max_length=120)
    version_name: str | None = Field(default=None, max_length=160)
    category: str = Field(min_length=1, max_length=64)
    fact_key: str = Field(min_length=1, max_length=120)
    fact_value: str = Field(min_length=1, max_length=12000)
    source_url: str = Field(min_length=12, max_length=1000)
    source_title: str = Field(min_length=1, max_length=240)
    source_type: Literal["official", "dealer", "other"] = "official"
    valid_until: datetime | None = None
    notes: str | None = None


class ProductKnowledgeResponse(BaseModel):
    id: UUID
    brand: str
    model_name: str
    version_name: str | None
    category: str
    fact_key: str
    fact_value: str
    source_url: str
    source_title: str
    source_type: str
    verification_status: str
    verified_at: datetime | None
    valid_until: datetime | None
    created_at: datetime


class ProductKnowledgeVerifyResponse(BaseModel):
    id: UUID
    verification_status: str
    verified_at: datetime
