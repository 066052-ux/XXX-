from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.database import get_db
from app.dependencies import Principal, get_current_principal
from app.models import Customer, FollowUpTask, Membership
from app.schemas import TaskCreate, TaskResponse, TaskUpdate

router = APIRouter(tags=["follow-up tasks"])
MANAGER_ROLES = {"owner", "admin", "manager"}


def visible_task_filter(principal: Principal):
    conditions = [FollowUpTask.organization_id == principal.organization.id]
    if principal.role == "sales":
        conditions.append(FollowUpTask.assignee_user_id == principal.user.id)
    return conditions


def visible_customer(db: Session, customer_id: UUID, principal: Principal) -> Customer | None:
    conditions = [Customer.id == customer_id, Customer.organization_id == principal.organization.id]
    if principal.role == "sales":
        conditions.append(Customer.owner_user_id == principal.user.id)
    return db.scalar(select(Customer).where(*conditions))


def validate_assignee(db: Session, assignee_id: UUID, principal: Principal) -> None:
    membership = db.scalar(select(Membership).where(
        Membership.organization_id == principal.organization.id,
        Membership.user_id == assignee_id, Membership.is_active.is_(True)))
    if membership is None:
        raise HTTPException(status_code=422, detail="Assignee must be an active organization member")


@router.post("/customers/{customer_id}/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def create_customer_task(customer_id: UUID, payload: TaskCreate,
                         principal: Principal = Depends(get_current_principal),
                         db: Session = Depends(get_db)) -> FollowUpTask:
    if principal.role == "analyst":
        raise HTTPException(status_code=403, detail="Read-only role")
    customer = visible_customer(db, customer_id, principal)
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    assignee_id = payload.assignee_user_id or principal.user.id
    if principal.role not in MANAGER_ROLES and assignee_id != principal.user.id:
        raise HTTPException(status_code=403, detail="Only managers can assign tasks to others")
    validate_assignee(db, assignee_id, principal)
    task = FollowUpTask(organization_id=principal.organization.id, customer_id=customer.id,
                        assignee_user_id=assignee_id, created_by_user_id=principal.user.id,
                        title=payload.title, description=payload.description, due_at=payload.due_at,
                        priority=payload.priority)
    db.add(task)
    db.flush()
    write_audit(db, organization_id=principal.organization.id, actor_user_id=principal.user.id,
                action="task.created", resource_type="follow_up_task", resource_id=str(task.id),
                changes={"assignee_user_id": str(assignee_id), "due_at": payload.due_at.isoformat()})
    db.commit()
    db.refresh(task)
    return task


@router.get("/tasks", response_model=list[TaskResponse])
def list_tasks(status_filter: str | None = Query(default=None, alias="status",
                 pattern="^(open|in_progress|completed|cancelled)$"),
               due_before: datetime | None = None, limit: int = Query(default=50, ge=1, le=200),
               offset: int = Query(default=0, ge=0),
               principal: Principal = Depends(get_current_principal),
               db: Session = Depends(get_db)) -> list[FollowUpTask]:
    statement = select(FollowUpTask).join(Customer, Customer.id == FollowUpTask.customer_id).where(*visible_task_filter(principal))
    if principal.role == "sales":
        statement = statement.where(Customer.owner_user_id == principal.user.id)
    if status_filter:
        statement = statement.where(FollowUpTask.status == status_filter)
    if due_before:
        statement = statement.where(FollowUpTask.due_at <= due_before)
    statement = statement.order_by(FollowUpTask.due_at.asc()).limit(limit).offset(offset)
    return list(db.scalars(statement).all())


@router.patch("/tasks/{task_id}", response_model=TaskResponse)
def update_task(task_id: UUID, payload: TaskUpdate,
                principal: Principal = Depends(get_current_principal),
                db: Session = Depends(get_db)) -> FollowUpTask:
    if principal.role == "analyst":
        raise HTTPException(status_code=403, detail="Read-only role")
    task = db.scalar(select(FollowUpTask).where(FollowUpTask.id == task_id, *visible_task_filter(principal)))
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if principal.role == "sales" and visible_customer(db, task.customer_id, principal) is None:
        raise HTTPException(status_code=404, detail="Task not found")
    changes = payload.model_dump(exclude_unset=True)
    if "assignee_user_id" in changes:
        if principal.role not in MANAGER_ROLES:
            raise HTTPException(status_code=403, detail="Only managers can reassign tasks")
        if changes["assignee_user_id"] is None:
            raise HTTPException(status_code=422, detail="Assignee cannot be null")
        validate_assignee(db, changes["assignee_user_id"], principal)
    for key, value in changes.items():
        setattr(task, key, value)
    if changes.get("status") == "completed":
        task.completed_at = datetime.now(timezone.utc)
    elif changes.get("status") in {"open", "in_progress", "cancelled"}:
        task.completed_at = None
    audit_changes = {k: (str(v) if isinstance(v, UUID) else
                         v.isoformat() if isinstance(v, datetime) else v) for k, v in changes.items()}
    write_audit(db, organization_id=principal.organization.id, actor_user_id=principal.user.id,
                action="task.updated", resource_type="follow_up_task", resource_id=str(task.id),
                changes=audit_changes)
    db.commit()
    db.refresh(task)
    return task
