from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import Principal, get_current_principal
from app.models import Customer, FollowUpTask, Interaction

router = APIRouter(prefix="/workbench", tags=["sales workbench"])


@router.get("/summary")
def get_workbench_summary(
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> dict:
    now = datetime.now(timezone.utc)
    business_timezone = ZoneInfo(principal.organization.timezone_name)
    local_now = now.astimezone(business_timezone)
    today_start = datetime.combine(local_now.date(), time.min, tzinfo=business_timezone)
    tomorrow_start = today_start + timedelta(days=1)

    customer_scope = [Customer.organization_id == principal.organization.id]
    task_scope = [FollowUpTask.organization_id == principal.organization.id]
    interaction_scope = [Interaction.organization_id == principal.organization.id]
    if principal.role == "sales":
        customer_scope.append(Customer.owner_user_id == principal.user.id)
        task_scope.extend([
            FollowUpTask.assignee_user_id == principal.user.id,
            Customer.owner_user_id == principal.user.id,
        ])
        interaction_scope.append(Customer.owner_user_id == principal.user.id)

    total_customers = db.scalar(
        select(func.count()).select_from(Customer).where(*customer_scope)
    ) or 0

    stage_rows = db.execute(
        select(Customer.stage, func.count())
        .where(*customer_scope)
        .group_by(Customer.stage)
        .order_by(Customer.stage)
    ).all()
    customers_by_stage = {stage: count for stage, count in stage_rows}

    task_base = select(func.count()).select_from(FollowUpTask).join(
        Customer, Customer.id == FollowUpTask.customer_id
    ).where(*task_scope)

    open_tasks = db.scalar(task_base.where(FollowUpTask.status.in_(["open", "in_progress"]))) or 0
    overdue_tasks = db.scalar(task_base.where(
        FollowUpTask.status.in_(["open", "in_progress"]),
        FollowUpTask.due_at < now,
    )) or 0
    due_today_tasks = db.scalar(task_base.where(
        FollowUpTask.status.in_(["open", "in_progress"]),
        FollowUpTask.due_at >= today_start,
        FollowUpTask.due_at < tomorrow_start,
    )) or 0

    recent_statement = (
        select(Interaction, Customer.name.label("customer_name"))
        .join(Customer, Customer.id == Interaction.customer_id)
        .where(*interaction_scope)
        .order_by(Interaction.occurred_at.desc())
        .limit(10)
    )
    recent_interactions = [
        {
            "id": str(interaction.id),
            "customer_id": str(interaction.customer_id),
            "customer_name": customer_name,
            "channel": interaction.channel,
            "direction": interaction.direction,
            "summary": interaction.summary,
            "occurred_at": interaction.occurred_at.isoformat(),
        }
        for interaction, customer_name in db.execute(recent_statement).all()
    ]

    upcoming_statement = (
        select(FollowUpTask, Customer.name.label("customer_name"))
        .join(Customer, Customer.id == FollowUpTask.customer_id)
        .where(
            *task_scope,
            FollowUpTask.status.in_(["open", "in_progress"]),
        )
        .order_by(FollowUpTask.due_at.asc())
        .limit(10)
    )
    upcoming_tasks = [
        {
            "id": str(task.id),
            "customer_id": str(task.customer_id),
            "customer_name": customer_name,
            "title": task.title,
            "due_at": task.due_at.isoformat(),
            "status": task.status,
            "priority": task.priority,
            "assignee_user_id": str(task.assignee_user_id),
        }
        for task, customer_name in db.execute(upcoming_statement).all()
    ]

    return {
        "generated_at": now.isoformat(),
        "timezone": principal.organization.timezone_name,
        "customer_count": total_customers,
        "customers_by_stage": customers_by_stage,
        "open_task_count": open_tasks,
        "overdue_task_count": overdue_tasks,
        "due_today_task_count": due_today_tasks,
        "upcoming_tasks": upcoming_tasks,
        "recent_interactions": recent_interactions,
    }
