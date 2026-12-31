from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field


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
    stage: str = Field(default="new", max_length=32)
    notes: str | None = None


class CustomerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    preferred_model: str | None = Field(default=None, max_length=120)
    budget_note: str | None = Field(default=None, max_length=500)
    purchase_timeline: str | None = Field(default=None, max_length=120)
    stage: str | None = Field(default=None, max_length=32)
    notes: str | None = None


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
