from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.database import get_db
from app.dependencies import Principal, get_current_principal
from app.models import Customer, Interaction
from app.schemas import InteractionCreate, InteractionResponse

router = APIRouter(tags=["customer activity"])


def customer_filter(principal: Principal):
    conditions = [Customer.organization_id == principal.organization.id]
    if principal.role == "sales":
        conditions.append(Customer.owner_user_id == principal.user.id)
    return conditions


@router.post("/customers/{customer_id}/interactions", response_model=InteractionResponse, status_code=status.HTTP_201_CREATED)
def create_interaction(customer_id: UUID, payload: InteractionCreate,
                       principal: Principal = Depends(get_current_principal),
                       db: Session = Depends(get_db)) -> Interaction:
    if principal.role == "analyst":
        raise HTTPException(status_code=403, detail="Read-only role")
    customer = db.scalar(select(Customer).where(Customer.id == customer_id, *customer_filter(principal)))
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    interaction = Interaction(organization_id=principal.organization.id, customer_id=customer.id,
                              owner_user_id=principal.user.id, created_by_user_id=principal.user.id,
                              **payload.model_dump())
    db.add(interaction)
    db.flush()
    write_audit(db, organization_id=principal.organization.id, actor_user_id=principal.user.id,
                action="interaction.created", resource_type="interaction", resource_id=str(interaction.id),
                changes={"channel": interaction.channel, "direction": interaction.direction})
    db.commit()
    db.refresh(interaction)
    return interaction


@router.get("/customers/{customer_id}/interactions", response_model=list[InteractionResponse])
def list_interactions(customer_id: UUID, limit: int = Query(default=50, ge=1, le=200),
                      offset: int = Query(default=0, ge=0),
                      principal: Principal = Depends(get_current_principal),
                      db: Session = Depends(get_db)) -> list[Interaction]:
    customer = db.scalar(select(Customer).where(Customer.id == customer_id, *customer_filter(principal)))
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    statement = (select(Interaction).where(Interaction.organization_id == principal.organization.id,
                  Interaction.customer_id == customer.id).order_by(Interaction.occurred_at.desc())
                  .limit(limit).offset(offset))
    return list(db.scalars(statement).all())
