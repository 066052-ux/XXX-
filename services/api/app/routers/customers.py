from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.database import get_db
from app.dependencies import Principal, get_current_principal
from app.models import Customer, Interaction, WeComContactProfile
from app.intelligence.customer_intelligence import build_customer_intelligence
from app.intelligence.conversation_analysis import analyze_conversation
from app.schemas import (CustomerCreate, CustomerResponse, CustomerUpdate, CustomerIntelligenceResponse, ConversationAnalysisRequest, ConversationAnalysisResponse, CustomerStageTransitionRequest)

router = APIRouter(prefix="/customers", tags=["customers"])


def customer_scope(principal: Principal):
    conditions = [Customer.organization_id == principal.organization.id]
    if principal.role == "sales":
        conditions.append(Customer.owner_user_id == principal.user.id)
    return conditions


@router.post("", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
def create_customer(
    payload: CustomerCreate,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> Customer:
    if principal.role == "analyst":
        raise HTTPException(status_code=403, detail="Read-only role")
    customer = Customer(
        organization_id=principal.organization.id,
        owner_user_id=principal.user.id,
        **payload.model_dump(),
    )
    db.add(customer)
    db.flush()
    write_audit(
        db,
        organization_id=principal.organization.id,
        actor_user_id=principal.user.id,
        action="customer.created",
        resource_type="customer",
        resource_id=str(customer.id),
        changes={"stage": customer.stage},
    )
    db.commit()
    db.refresh(customer)
    return customer


@router.get("", response_model=list[CustomerResponse])
def list_customers(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> list[Customer]:
    statement = (
        select(Customer)
        .where(*customer_scope(principal))
        .order_by(Customer.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(statement).all())


@router.get("/{customer_id}", response_model=CustomerResponse)
def get_customer(
    customer_id: UUID,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> Customer:
    customer = db.scalar(
        select(Customer).where(Customer.id == customer_id, *customer_scope(principal))
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    return customer


@router.patch("/{customer_id}", response_model=CustomerResponse)
def update_customer(
    customer_id: UUID,
    payload: CustomerUpdate,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> Customer:
    if principal.role == "analyst":
        raise HTTPException(status_code=403, detail="Read-only role")
    customer = db.scalar(
        select(Customer).where(Customer.id == customer_id, *customer_scope(principal))
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")

    changes = payload.model_dump(exclude_unset=True)
    if "stage" in changes:
        raise HTTPException(
            status_code=409,
            detail="Use the dedicated customer stage transition endpoint",
        )
    for key, value in changes.items():
        setattr(customer, key, value)
    write_audit(
        db,
        organization_id=principal.organization.id,
        actor_user_id=principal.user.id,
        action="customer.updated",
        resource_type="customer",
        resource_id=str(customer.id),
        changes=changes,
    )
    db.commit()
    db.refresh(customer)
    return customer


@router.get("/{customer_id}/intelligence", response_model=CustomerIntelligenceResponse)
def get_customer_intelligence(
    customer_id: UUID,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> dict:
    customer = db.scalar(
        select(Customer).where(Customer.id == customer_id, *customer_scope(principal))
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")

    interactions = list(db.scalars(
        select(Interaction).where(
            Interaction.organization_id == principal.organization.id,
            Interaction.customer_id == customer.id,
        ).order_by(Interaction.occurred_at.desc()).limit(100)
    ).all())
    profile = db.scalar(
        select(WeComContactProfile).where(
            WeComContactProfile.organization_id == principal.organization.id,
            WeComContactProfile.customer_id == customer.id,
        ).order_by(WeComContactProfile.synced_at.desc())
    )
    return build_customer_intelligence(customer, interactions, profile)


@router.post("/{customer_id}/conversation-analysis", response_model=ConversationAnalysisResponse)
def analyze_customer_conversation(
    customer_id: UUID,
    payload: ConversationAnalysisRequest,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> dict:
    customer = db.scalar(
        select(Customer).where(Customer.id == customer_id, *customer_scope(principal))
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")

    # Raw conversation text is processed in memory only; it is not persisted or logged.
    return analyze_conversation(
        customer_id=str(customer.id),
        channel=payload.channel,
        text=payload.conversation_text,
    )


STAGE_TRANSITIONS = {
    "new": {"contacted"},
    "contacted": {"qualified", "new"},
    "qualified": {"test_drive", "quoted", "negotiating", "lost"},
    "test_drive": {"quoted", "negotiating", "lost"},
    "quoted": {"negotiating", "won", "lost"},
    "negotiating": {"quoted", "won", "lost"},
    "won": set(),
    "lost": set(),
}


@router.post("/{customer_id}/stage", response_model=CustomerResponse)
def transition_customer_stage(
    customer_id: UUID,
    payload: CustomerStageTransitionRequest,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> Customer:
    if principal.role == "analyst":
        raise HTTPException(status_code=403, detail="Read-only role")
    customer = db.scalar(
        select(Customer).where(Customer.id == customer_id, *customer_scope(principal))
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    previous_stage = customer.stage
    if payload.stage == previous_stage:
        raise HTTPException(status_code=409, detail="Customer is already in this stage")
    if payload.stage not in STAGE_TRANSITIONS.get(previous_stage, set()):
        raise HTTPException(
            status_code=409,
            detail=f"Invalid customer stage transition: {previous_stage} -> {payload.stage}",
        )
    customer.stage = payload.stage
    write_audit(
        db,
        organization_id=principal.organization.id,
        actor_user_id=principal.user.id,
        action="customer.stage_changed",
        resource_type="customer",
        resource_id=str(customer.id),
        changes={"from": previous_stage, "to": payload.stage},
    )
    db.commit()
    db.refresh(customer)
    return customer
