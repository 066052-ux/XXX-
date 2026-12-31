from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.database import get_db
from app.dependencies import Principal, get_current_principal
from app.models import Customer, FollowUpTask, Interaction, Membership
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


@router.get("/tasks/overview")
def task_overview(
    stale_days: int = Query(default=3, ge=1, le=30),
    limit: int = Query(default=20, ge=1, le=100),
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> dict:
    """Return actionable task queues and customers without recent contact."""
    try:
        org_tz = ZoneInfo(principal.organization.timezone_name or "Asia/Shanghai")
    except (ZoneInfoNotFoundError, ValueError):
        org_tz = ZoneInfo("Asia/Shanghai")

    now_local = datetime.now(org_tz)
    now_utc = now_local.astimezone(timezone.utc)
    today_start = datetime.combine(now_local.date(), time.min, tzinfo=org_tz).astimezone(timezone.utc)
    tomorrow_start = (datetime.combine(now_local.date(), time.min, tzinfo=org_tz)
                      + timedelta(days=1)).astimezone(timezone.utc)
    active_statuses = ("open", "in_progress")

    task_statement = (
        select(FollowUpTask, Customer.name.label("customer_name"), Customer.stage.label("customer_stage"))
        .join(Customer, Customer.id == FollowUpTask.customer_id)
        .where(
            *visible_task_filter(principal),
            Customer.organization_id == principal.organization.id,
            FollowUpTask.status.in_(active_statuses),
        )
    )
    if principal.role == "sales":
        task_statement = task_statement.where(Customer.owner_user_id == principal.user.id)

    task_rows = db.execute(task_statement.order_by(FollowUpTask.due_at.asc())).all()
    overdue = []
    due_today = []
    for task, customer_name, customer_stage in task_rows:
        due_value = task.due_at
        if due_value.tzinfo is None:
            due_value = due_value.replace(tzinfo=timezone.utc)
        item = {
            "id": str(task.id),
            "customer_id": str(task.customer_id),
            "customer_name": customer_name,
            "customer_stage": customer_stage,
            "title": task.title,
            "assignee_user_id": str(task.assignee_user_id),
            "due_at": task.due_at.isoformat(),
            "priority": task.priority,
            "status": task.status,
        }
        if due_value < now_utc:
            overdue.append(item)
        elif today_start <= due_value < tomorrow_start:
            due_today.append(item)

    last_contact = (
        select(Interaction.customer_id.label("customer_id"),
               func.max(Interaction.occurred_at).label("last_interaction_at"))
        .where(Interaction.organization_id == principal.organization.id)
        .group_by(Interaction.customer_id)
        .subquery()
    )
    customer_statement = (
        select(Customer, last_contact.c.last_interaction_at)
        .outerjoin(last_contact, last_contact.c.customer_id == Customer.id)
        .where(
            Customer.organization_id == principal.organization.id,
            Customer.stage.notin_({"won", "lost"}),
        )
    )
    if principal.role == "sales":
        customer_statement = customer_statement.where(Customer.owner_user_id == principal.user.id)

    stale_cutoff = now_utc - timedelta(days=stale_days)
    stale_customers = []
    for customer, last_interaction_at in db.execute(customer_statement).all():
        last_contact_at = last_interaction_at or customer.created_at
        if last_contact_at is None:
            continue
        if last_contact_at.tzinfo is None:
            last_contact_at = last_contact_at.replace(tzinfo=timezone.utc)
        if last_contact_at <= stale_cutoff:
            stale_customers.append({
                "customer_id": str(customer.id),
                "name": customer.name,
                "stage": customer.stage,
                "owner_user_id": str(customer.owner_user_id),
                "last_contact_at": last_contact_at.isoformat(),
                "stale_days": max(0, (now_utc - last_contact_at).days),
            })
    stale_customers.sort(key=lambda item: item["last_contact_at"])

    # Transparent operational score, not a conversion-probability model.
    overdue_by_customer: dict[str, int] = {}
    for item in overdue:
        overdue_by_customer[item["customer_id"]] = overdue_by_customer.get(item["customer_id"], 0) + 1

    priority_customers = []
    for customer, last_interaction_at in db.execute(customer_statement).all():
        last_contact_at = last_interaction_at or customer.created_at
        if last_contact_at is None:
            contact_age_days = 0
        else:
            if last_contact_at.tzinfo is None:
                last_contact_at = last_contact_at.replace(tzinfo=timezone.utc)
            contact_age_days = max(0, (now_utc - last_contact_at).days)

        score = {
            "new": 10,
            "contacted": 15,
            "qualified": 25,
            "test_drive": 30,
            "quoted": 25,
            "negotiating": 25,
        }.get(customer.stage, 0)
        reasons = [f"当前销售阶段：{customer.stage}"]
        if contact_age_days >= stale_days:
            score += min(25, 10 + (contact_age_days - stale_days) * 3)
            reasons.append(f"已 {contact_age_days} 天没有记录沟通")
        if not customer.preferred_model:
            score += 5
            reasons.append("意向车型尚未确认")
        if not customer.budget_note:
            score += 3
            reasons.append("预算信息尚未记录")
        if not customer.purchase_timeline:
            score += 7
            reasons.append("购车时间尚未确认")
        overdue_count = overdue_by_customer.get(str(customer.id), 0)
        if overdue_count:
            score += min(20, overdue_count * 10)
            reasons.append(f"有 {overdue_count} 项逾期任务")

        priority = "high" if score >= 50 else "medium" if score >= 30 else "normal"
        priority_customers.append({
            "customer_id": str(customer.id),
            "name": customer.name,
            "stage": customer.stage,
            "priority_score": score,
            "priority": priority,
            "reasons": reasons,
            "last_contact_at": last_contact_at.isoformat() if last_contact_at else None,
            "days_since_contact": contact_age_days,
            "overdue_task_count": overdue_count,
        })
    priority_customers.sort(
        key=lambda item: (item["priority_score"], item["days_since_contact"]),
        reverse=True,
    )

    return {
        "generated_at": now_utc.isoformat(),
        "timezone": org_tz.key,
        "stale_days_threshold": stale_days,
        "overdue_count": len(overdue),
        "due_today_count": len(due_today),
        "stale_customer_count": len(stale_customers),
        "overdue_tasks": overdue[:limit],
        "due_today_tasks": due_today[:limit],
        "stale_customers": stale_customers[:limit],
        "priority_customers": priority_customers[:limit],
        "limitations": [
            "逾期状态由当前时间与任务截止时间实时计算，不会修改任务状态。",
            "失联判断基于已记录的互动时间；没有互动记录时使用客户创建时间作为保守代理。",
            "默认失联阈值为 3 天，可通过 stale_days 调整；该阈值尚非经销商正式 SLA。",
            "客户优先级分数是透明的运营规则分，不是成交概率或经过训练的预测模型。",
            "优先级规则仅使用销售阶段、沟通间隔、车型/预算/购车时间字段缺失和逾期任务数量。",
            "当前接口提供工作台数据，不主动发送微信或短信通知。",
        ],
    }




@router.get("/tasks/daily-plan")
def daily_sales_plan(
    stale_days: int = Query(default=3, ge=1, le=30),
    limit: int = Query(default=20, ge=1, le=100),
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> dict:
    """Build a read-only daily sales action list from scoped CRM evidence."""
    overview = task_overview(
        stale_days=stale_days,
        limit=limit,
        principal=principal,
        db=db,
    )
    stage_actions = {
        "new": "完成首次联系，确认客户是否方便沟通及购车初衷。",
        "contacted": "补齐车型、预算和购车时间，确认是否进入有效意向。",
        "qualified": "核实核心需求与决策条件，提出试驾安排。",
        "test_drive": "回访试驾体验，记录满意点、异议和下一步决策时间。",
        "quoted": "确认客户是否理解报价构成，收集价格与配置方面的具体疑问。",
        "negotiating": "确认尚未解决的决策障碍、参与决策人员及下一次沟通节点。",
    }
    focus_customers = []
    for item in overview["priority_customers"]:
        focus_customers.append({
            **item,
            "recommended_action": stage_actions.get(
                item["stage"],
                "核实客户当前购车计划，并确认是否仍需继续跟进。",
            ),
            "action_basis": item["reasons"],
        })

    task_items = [
        {**item, "urgency": "overdue", "recommended_action": "优先处理逾期任务，并在完成后记录真实沟通结果。"}
        for item in overview["overdue_tasks"]
    ] + [
        {**item, "urgency": "due_today", "recommended_action": "按计划完成今日跟进，并更新客户时间线。"}
        for item in overview["due_today_tasks"]
    ]
    task_items.sort(key=lambda item: (0 if item["urgency"] == "overdue" else 1, item["due_at"]))

    return {
        "generated_at": overview["generated_at"],
        "timezone": overview["timezone"],
        "task_count": len(task_items),
        "overdue_task_count": overview["overdue_count"],
        "due_today_task_count": overview["due_today_count"],
        "customer_focus_count": len(focus_customers),
        "task_items": task_items,
        "customer_focus": focus_customers,
        "limitations": [
            "这是只读销售工作清单，不会自动创建、分配、完成任务或发送消息。",
            "客户排序沿用可解释的 CRM 运营规则分，不代表成交概率。",
            "跟进建议按客户当前阶段生成，销售应以客户明确表达和最新事实为准。",
            "数据范围遵循当前用户的组织与销售负责人权限。",
        ],
    }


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
