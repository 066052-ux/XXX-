from datetime import datetime, timezone
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, or_
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.database import get_db
from app.dependencies import Principal, get_current_principal
from app.models import ProductKnowledgeEntry
from app.schemas import ProductKnowledgeCreate, ProductKnowledgeResponse, ProductKnowledgeVerifyResponse

router = APIRouter(prefix="/product-knowledge", tags=["product-knowledge"])
MANAGER_ROLES = {"owner", "admin", "manager"}
OFFICIAL_DOMAINS = {"hima.auto", "huawei.com", "consumer.huawei.com"}


def _validate_source(source_url: str, source_type: str) -> None:
    parsed = urlsplit(source_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(status_code=422, detail="Source must be a valid HTTPS URL")
    if source_type == "official":
        host = parsed.hostname.lower()
        if not any(host == domain or host.endswith("." + domain) for domain in OFFICIAL_DOMAINS):
            raise HTTPException(status_code=422, detail="Official source must use an approved Huawei or HIMA domain")


@router.get("", response_model=list[ProductKnowledgeResponse])
def list_product_knowledge(
    model_name: str | None = Query(default=None, max_length=120),
    category: str | None = Query(default=None, max_length=64),
    include_pending: bool = False,
    limit: int = Query(default=100, ge=1, le=200),
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    conditions = [ProductKnowledgeEntry.organization_id == principal.organization.id]
    if model_name:
        conditions.append(ProductKnowledgeEntry.model_name == model_name)
    if category:
        conditions.append(ProductKnowledgeEntry.category == category)
    now = datetime.now(timezone.utc)
    conditions.append(or_(ProductKnowledgeEntry.valid_until.is_(None), ProductKnowledgeEntry.valid_until > now))
    if include_pending and principal.role in MANAGER_ROLES:
        conditions.append(ProductKnowledgeEntry.verification_status.in_(["pending", "verified"]))
    else:
        conditions.append(ProductKnowledgeEntry.verification_status == "verified")
    return list(db.scalars(
        select(ProductKnowledgeEntry).where(*conditions)
        .order_by(ProductKnowledgeEntry.model_name, ProductKnowledgeEntry.category, ProductKnowledgeEntry.fact_key)
        .limit(limit)
    ).all())


@router.get("/compare")
def compare_product_knowledge(
    model_name: str = Query(min_length=1, max_length=120),
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    entries = list(db.scalars(
        select(ProductKnowledgeEntry).where(
            ProductKnowledgeEntry.organization_id == principal.organization.id,
            ProductKnowledgeEntry.model_name == model_name,
            ProductKnowledgeEntry.verification_status == "verified",
            or_(ProductKnowledgeEntry.valid_until.is_(None), ProductKnowledgeEntry.valid_until > now),
        ).order_by(ProductKnowledgeEntry.version_name, ProductKnowledgeEntry.category, ProductKnowledgeEntry.fact_key)
    ).all())
    versions: dict[str, list[dict]] = {}
    for entry in entries:
        version = entry.version_name or "未指定版本"
        versions.setdefault(version, []).append({
            "category": entry.category,
            "fact_key": entry.fact_key,
            "fact_value": entry.fact_value,
            "source_url": entry.source_url,
            "source_title": entry.source_title,
            "verified_at": entry.verified_at,
        })
    return {
        "brand": "尊界",
        "model_name": model_name,
        "versions": [
            {"version_name": version, "facts": facts}
            for version, facts in versions.items()
        ],
        "comparison_note": "仅展示本组织已人工核验且未过期的知识条目；缺失字段不代表车型不具备该配置。",
    }


@router.post("", response_model=ProductKnowledgeResponse, status_code=status.HTTP_201_CREATED)
def create_product_knowledge(
    payload: ProductKnowledgeCreate,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    if principal.role not in MANAGER_ROLES:
        raise HTTPException(status_code=403, detail="Manager role required")
    _validate_source(payload.source_url, payload.source_type)
    entry = ProductKnowledgeEntry(
        organization_id=principal.organization.id,
        created_by_user_id=principal.user.id,
        brand="尊界",
        verification_status="pending",
        **payload.model_dump(),
    )
    db.add(entry)
    db.flush()
    write_audit(
        db, organization_id=principal.organization.id, actor_user_id=principal.user.id,
        action="product_knowledge.created", resource_type="product_knowledge",
        resource_id=str(entry.id), changes={"model_name": entry.model_name, "fact_key": entry.fact_key, "verification_status": "pending"},
    )
    db.commit()
    db.refresh(entry)
    return entry


@router.post("/{entry_id}/verify", response_model=ProductKnowledgeVerifyResponse)
def verify_product_knowledge(
    entry_id: UUID,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    if principal.role not in MANAGER_ROLES:
        raise HTTPException(status_code=403, detail="Manager role required")
    entry = db.scalar(select(ProductKnowledgeEntry).where(
        ProductKnowledgeEntry.id == entry_id,
        ProductKnowledgeEntry.organization_id == principal.organization.id,
    ))
    if entry is None:
        raise HTTPException(status_code=404, detail="Knowledge entry not found")
    if entry.source_type == "official":
        _validate_source(entry.source_url, entry.source_type)
    expiry = entry.valid_until
    if expiry is not None and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry is not None and expiry <= datetime.now(timezone.utc):
        raise HTTPException(status_code=409, detail="Expired knowledge cannot be verified")
    entry.verification_status = "verified"
    entry.verified_by_user_id = principal.user.id
    entry.verified_at = datetime.now(timezone.utc)
    write_audit(
        db, organization_id=principal.organization.id, actor_user_id=principal.user.id,
        action="product_knowledge.verified", resource_type="product_knowledge",
        resource_id=str(entry.id), changes={"verification_status": "verified", "source_url": entry.source_url},
    )
    db.commit()
    db.refresh(entry)
    return {"id": entry.id, "verification_status": entry.verification_status, "verified_at": entry.verified_at}
