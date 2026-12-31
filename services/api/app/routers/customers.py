from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.database import get_db
from app.dependencies import Principal, get_current_principal
from app.models import Customer, FollowUpTask, Interaction, WeComContactProfile
from app.intelligence.customer_intelligence import build_customer_intelligence
from app.intelligence.conversation_analysis import analyze_conversation
from app.schemas import (CustomerCreate, CustomerResponse, CustomerUpdate, CustomerIntelligenceResponse, ConversationAnalysisRequest, ConversationAnalysisResponse, CustomerStageTransitionRequest, FollowUpResultCreate, FollowUpResultResponse)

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
        stage=customer.stage,
        preferred_model=customer.preferred_model,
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

    # Stage-driven follow-up is created in the same transaction as the stage change.
    # The 24-hour SLA is a conservative default, not a dealer-specific commitment.
    follow_up_titles = {
        "contacted": "尊界销售自动跟进：首次需求确认",
        "qualified": "尊界销售自动跟进：确认购车需求与预算",
        "test_drive": "尊界销售自动跟进：试驾后回访",
        "quoted": "尊界销售自动跟进：报价后跟进",
        "negotiating": "尊界销售自动跟进：商务沟通跟进",
    }
    task_title = follow_up_titles.get(payload.stage)
    if task_title:
        existing_task = db.scalar(
            select(FollowUpTask).where(
                FollowUpTask.organization_id == principal.organization.id,
                FollowUpTask.customer_id == customer.id,
                FollowUpTask.assignee_user_id == customer.owner_user_id,
                FollowUpTask.title == task_title,
                FollowUpTask.status.in_({"open", "in_progress"}),
            )
        )
        if existing_task is None:
            priority = "high" if payload.stage in {"qualified", "test_drive", "quoted", "negotiating"} else "normal"
            db.add(FollowUpTask(
                organization_id=principal.organization.id,
                customer_id=customer.id,
                assignee_user_id=customer.owner_user_id,
                created_by_user_id=principal.user.id,
                title=task_title,
                description=(
                    f"客户阶段已从 {previous_stage} 变更为 {payload.stage}。"
                    "请结合客户实际沟通记录完成跟进并更新任务。"
                    "默认时限为 24 小时，可由团队按实际销售 SLA 调整。"
                ),
                due_at=datetime.now(timezone.utc) + timedelta(hours=24),
                status="open",
                priority=priority,
            ))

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


@router.post("/{customer_id}/follow-up-results", response_model=FollowUpResultResponse, status_code=status.HTTP_201_CREATED)
def record_follow_up_result(
    customer_id: UUID,
    payload: FollowUpResultCreate,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> dict:
    """Persist a verified sales outcome and close/create tasks atomically."""
    if principal.role == "analyst":
        raise HTTPException(status_code=403, detail="Read-only role")
    customer = db.scalar(
        select(Customer).where(Customer.id == customer_id, *customer_scope(principal))
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")

    task = None
    if payload.task_id:
        task = db.scalar(
            select(FollowUpTask).where(
                FollowUpTask.id == payload.task_id,
                FollowUpTask.organization_id == principal.organization.id,
                FollowUpTask.customer_id == customer.id,
            )
        )
        if task is None:
            raise HTTPException(status_code=404, detail="Follow-up task not found")
        if principal.role == "sales" and task.assignee_user_id != principal.user.id:
            raise HTTPException(status_code=404, detail="Follow-up task not found")
        if task.status not in {"open", "in_progress"}:
            raise HTTPException(status_code=409, detail="Follow-up task is not open")

    previous_stage = customer.stage
    if payload.next_stage and payload.next_stage != previous_stage:
        if payload.next_stage not in STAGE_TRANSITIONS.get(previous_stage, set()):
            raise HTTPException(
                status_code=409,
                detail=f"Invalid customer stage transition: {previous_stage} -> {payload.next_stage}",
            )
        customer.stage = payload.next_stage

    now = datetime.now(timezone.utc)
    interaction = Interaction(
        organization_id=principal.organization.id,
        customer_id=customer.id,
        owner_user_id=customer.owner_user_id,
        created_by_user_id=principal.user.id,
        channel=payload.channel,
        direction=payload.direction,
        summary=payload.summary,
        occurred_at=payload.occurred_at,
    )
    db.add(interaction)
    db.flush()

    completed_task_id = None
    if task is not None:
        task.status = "completed"
        task.completed_at = now
        completed_task_id = task.id
        write_audit(
            db,
            organization_id=principal.organization.id,
            actor_user_id=principal.user.id,
            action="task.completed_from_follow_up",
            resource_type="follow_up_task",
            resource_id=str(task.id),
            changes={"interaction_id": str(interaction.id), "outcome": payload.outcome},
        )

    next_task = None
    if payload.next_task_title and payload.next_task_due_at:
        next_task = FollowUpTask(
            organization_id=principal.organization.id,
            customer_id=customer.id,
            assignee_user_id=customer.owner_user_id,
            created_by_user_id=principal.user.id,
            title=payload.next_task_title,
            description=f"根据跟进结果（{payload.outcome}）创建；请按实际沟通内容执行。",
            due_at=payload.next_task_due_at,
            status="open",
            priority=payload.next_task_priority,
        )
        db.add(next_task)
        db.flush()
        write_audit(
            db,
            organization_id=principal.organization.id,
            actor_user_id=principal.user.id,
            action="task.created_from_follow_up",
            resource_type="follow_up_task",
            resource_id=str(next_task.id),
            changes={"interaction_id": str(interaction.id), "outcome": payload.outcome},
        )

    write_audit(
        db,
        organization_id=principal.organization.id,
        actor_user_id=principal.user.id,
        action="customer.follow_up_recorded",
        resource_type="customer",
        resource_id=str(customer.id),
        changes={
            "outcome": payload.outcome,
            "interaction_id": str(interaction.id),
            "completed_task_id": str(completed_task_id) if completed_task_id else None,
            "next_task_id": str(next_task.id) if next_task else None,
            "stage_from": previous_stage,
            "stage_to": customer.stage,
        },
    )
    if customer.stage != previous_stage:
        write_audit(
            db,
            organization_id=principal.organization.id,
            actor_user_id=principal.user.id,
            action="customer.stage_changed",
            resource_type="customer",
            resource_id=str(customer.id),
            changes={"from": previous_stage, "to": customer.stage, "source": "follow_up_result"},
        )

    db.commit()
    return {
        "customer_id": customer.id,
        "interaction_id": interaction.id,
        "outcome": payload.outcome,
        "customer_stage": customer.stage,
        "completed_task_id": completed_task_id,
        "next_task_id": next_task.id if next_task else None,
        "recorded_at": now,
    }
