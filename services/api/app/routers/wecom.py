import hashlib
from datetime import datetime, timezone
from uuid import UUID

from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.config import settings
from app.database import get_db
from app.integrations.wecom_client import WeComAPIError, WeComContactClient
from app.integrations.wecom_crypto import (
    WeComPayloadError,
    decrypt_echo,
    decrypt_message,
    parse_xml_message,
    verify_signature,
)
from app.dependencies import Principal, get_current_principal
from app.integrations.wecom_schemas import (
    WeComEventResponse,
    WeComLinkRequest,
    WeComLinkResponse,
    WeComProcessEventRequest,
    WeComProcessEventResponse,
    WeComContactProfileResponse,
)
from app.models import Customer, FollowUpTask, Interaction, Organization, WeComCallbackEvent, WeComContactLink, WeComContactProfile

router = APIRouter(prefix="/integrations/wecom", tags=["WeCom integration"])


def require_wecom_config() -> None:
    if not settings.wecom_enabled:
        raise HTTPException(status_code=503, detail="WeCom callback integration is not configured")


def verify_or_reject(timestamp: str, nonce: str, encrypted: str, signature: str) -> None:
    if not verify_signature(settings.wecom_token, timestamp, nonce, encrypted, signature):
        raise HTTPException(status_code=403, detail="Invalid WeCom callback signature")


@router.get("/callback")
def verify_callback(
    msg_signature: str = Query(...),
    timestamp: str = Query(...),
    nonce: str = Query(...),
    echostr: str = Query(...),
) -> Response:
    require_wecom_config()
    verify_or_reject(timestamp, nonce, echostr, msg_signature)
    try:
        echo = decrypt_echo(settings.wecom_encoding_aes_key, echostr, settings.wecom_corp_id)
    except WeComPayloadError as exc:
        raise HTTPException(status_code=403, detail="Invalid WeCom verification payload") from exc
    return Response(content=echo, media_type="text/plain")


@router.post("/callback")
async def receive_callback(
    request: Request,
    msg_signature: str = Query(...),
    timestamp: str = Query(...),
    nonce: str = Query(...),
    db: Session = Depends(get_db),
) -> Response:
    require_wecom_config()
    try:
        body = await request.body()
        if len(body) > 1_048_576:
            raise HTTPException(status_code=413, detail="WeCom callback payload too large")
        from xml.etree import ElementTree
        root = ElementTree.fromstring(body)
        encrypted = root.findtext("Encrypt")
        if not encrypted:
            raise WeComPayloadError("Missing Encrypt element")
        verify_or_reject(timestamp, nonce, encrypted, msg_signature)
        plaintext = decrypt_message(
            settings.wecom_encoding_aes_key, encrypted, settings.wecom_corp_id
        )
        event = parse_xml_message(plaintext)
    except HTTPException:
        raise
    except (ValueError, WeComPayloadError) as exc:
        raise HTTPException(status_code=400, detail="Invalid WeCom callback payload") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Malformed WeCom callback XML") from exc

    callback_corp_id = event.get("ToUserName") or event.get("AuthCorpId")
    if callback_corp_id != settings.wecom_corp_id:
        raise HTTPException(status_code=403, detail="WeCom corporation mismatch")

    organization = db.scalar(
        select(Organization).where(
            Organization.slug == settings.wecom_organization_slug,
            Organization.is_active.is_(True),
        )
    )
    if organization is None:
        raise HTTPException(status_code=503, detail="Configured organization is unavailable")

    event_hash = hashlib.sha256(plaintext.encode("utf-8")).hexdigest()
    cipher = Fernet(settings.wecom_event_encryption_key.encode("utf-8"))
    external_user_id = event.get("ExternalUserID") or None
    user_id = event.get("UserID") or None
    record = WeComCallbackEvent(
        organization_id=organization.id,
        event_hash=event_hash,
        event_type=event.get("Event") or event.get("InfoType") or event.get("MsgType") or "unknown",
        change_type=event.get("ChangeType") or None,
        external_user_id_ciphertext=cipher.encrypt(external_user_id.encode()).decode() if external_user_id else None,
        user_id_ciphertext=cipher.encrypt(user_id.encode()).decode() if user_id else None,
        received_at=datetime.now(timezone.utc),
        processing_status="received",
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        duplicate = db.scalar(
            select(WeComCallbackEvent.id).where(
                WeComCallbackEvent.organization_id == organization.id,
                WeComCallbackEvent.event_hash == event_hash,
            )
        )
        if duplicate is None:
            raise HTTPException(status_code=500, detail="Unable to persist WeCom callback event")
    return Response(content="success", media_type="text/plain")


def require_wecom_manager(principal: Principal) -> None:
    if principal.role not in {"owner", "admin", "manager"}:
        raise HTTPException(status_code=403, detail="Manager role required")


@router.get("/events", response_model=list[WeComEventResponse])
def list_callback_events(
    status_filter: str = Query(default="received", alias="status", pattern="^(received|linked|processed)$"),
    limit: int = Query(default=50, ge=1, le=200),
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> list[WeComCallbackEvent]:
    require_wecom_manager(principal)
    statement = (
        select(WeComCallbackEvent)
        .where(
            WeComCallbackEvent.organization_id == principal.organization.id,
            WeComCallbackEvent.processing_status == status_filter,
        )
        .order_by(WeComCallbackEvent.received_at.desc())
        .limit(limit)
    )
    return list(db.scalars(statement).all())


@router.post("/events/{event_id}/link-customer", response_model=WeComLinkResponse)
def link_event_to_customer(
    event_id: UUID,
    payload: WeComLinkRequest,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> WeComLinkResponse:
    require_wecom_manager(principal)
    if not settings.wecom_enabled:
        raise HTTPException(status_code=503, detail="WeCom callback integration is not configured")
    event = db.scalar(
        select(WeComCallbackEvent).where(
            WeComCallbackEvent.id == event_id,
            WeComCallbackEvent.organization_id == principal.organization.id,
        )
    )
    if event is None:
        raise HTTPException(status_code=404, detail="WeCom event not found")
    if not event.external_user_id_ciphertext:
        raise HTTPException(status_code=422, detail="Event does not contain an external contact identifier")
    customer = db.scalar(
        select(Customer).where(
            Customer.id == payload.customer_id,
            Customer.organization_id == principal.organization.id,
        )
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")

    try:
        external_user_id = Fernet(settings.wecom_event_encryption_key.encode()).decrypt(
            event.external_user_id_ciphertext.encode()
        ).decode()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Unable to decrypt WeCom contact identifier") from exc

    external_hash = hashlib.sha256(external_user_id.encode()).hexdigest()
    link = db.scalar(
        select(WeComContactLink).where(
            WeComContactLink.organization_id == principal.organization.id,
            WeComContactLink.external_user_id_hash == external_hash,
        )
    )
    if link is None:
        link = WeComContactLink(
            organization_id=principal.organization.id,
            external_user_id_hash=external_hash,
            external_user_id_ciphertext=event.external_user_id_ciphertext,
            customer_id=customer.id,
            linked_by_user_id=principal.user.id,
        )
        db.add(link)
    else:
        link.customer_id = customer.id
        link.external_user_id_ciphertext = event.external_user_id_ciphertext
        link.linked_by_user_id = principal.user.id
        link.updated_at = datetime.now(timezone.utc)

    event.processing_status = "linked"
    event.processed_at = None
    db.flush()
    write_audit(
        db,
        organization_id=principal.organization.id,
        actor_user_id=principal.user.id,
        action="wecom.contact_linked",
        resource_type="wecom_contact_link",
        resource_id=str(link.id),
        changes={"customer_id": str(customer.id), "event_id": str(event.id)},
    )
    db.commit()
    return WeComLinkResponse(event_id=event.id, customer_id=customer.id, linked=True)


@router.post("/events/{event_id}/create-follow-up", response_model=WeComProcessEventResponse)
def create_follow_up_from_event(
    event_id: UUID,
    payload: WeComProcessEventRequest,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> WeComProcessEventResponse:
    if principal.role == "analyst":
        raise HTTPException(status_code=403, detail="Read-only role")
    if payload.priority not in {"low", "normal", "high", "urgent"}:
        raise HTTPException(status_code=422, detail="Invalid task priority")
    if payload.due_at.tzinfo is None or payload.due_at.utcoffset() is None:
        raise HTTPException(status_code=422, detail="due_at must include timezone")

    event = db.scalar(
        select(WeComCallbackEvent).where(
            WeComCallbackEvent.id == event_id,
            WeComCallbackEvent.organization_id == principal.organization.id,
        )
    )
    if event is None:
        raise HTTPException(status_code=404, detail="WeCom event not found")
    if event.processing_status == "processed":
        raise HTTPException(status_code=409, detail="WeCom event has already been processed")
    if event.processing_status != "linked" or not event.external_user_id_ciphertext:
        raise HTTPException(status_code=409, detail="Link this WeCom event to a CRM customer first")

    try:
        external_user_id = Fernet(settings.wecom_event_encryption_key.encode()).decrypt(
            event.external_user_id_ciphertext.encode()
        ).decode()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Unable to decrypt WeCom contact identifier") from exc

    external_hash = hashlib.sha256(external_user_id.encode()).hexdigest()
    link = db.scalar(
        select(WeComContactLink).where(
            WeComContactLink.organization_id == principal.organization.id,
            WeComContactLink.external_user_id_hash == external_hash,
        )
    )
    if link is None:
        raise HTTPException(status_code=409, detail="WeCom contact link is missing")

    customer = db.scalar(
        select(Customer).where(
            Customer.id == link.customer_id,
            Customer.organization_id == principal.organization.id,
        )
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="CRM customer not found")
    if principal.role == "sales" and customer.owner_user_id != principal.user.id:
        raise HTTPException(status_code=404, detail="CRM customer not found")

    interaction = Interaction(
        organization_id=principal.organization.id,
        customer_id=customer.id,
        owner_user_id=customer.owner_user_id,
        created_by_user_id=principal.user.id,
        channel="wechat",
        direction="internal",
        summary=(
            f"企业微信客户联系事件：{event.event_type}"
            + (f" / {event.change_type}" if event.change_type else "")
            + "。本记录仅表示平台事件，不代表已获取聊天正文或客户购买意向。"
        ),
        occurred_at=event.received_at,
        external_event_id=f"wecom:{event.event_hash}",
    )
    task = FollowUpTask(
        organization_id=principal.organization.id,
        customer_id=customer.id,
        assignee_user_id=customer.owner_user_id,
        created_by_user_id=principal.user.id,
        title=payload.task_title,
        description=payload.task_description,
        due_at=payload.due_at,
        priority=payload.priority,
        status="open",
    )
    event.processing_status = "processed"
    event.processed_at = datetime.now(timezone.utc)
    db.add_all([interaction, task])
    db.flush()
    write_audit(
        db,
        organization_id=principal.organization.id,
        actor_user_id=principal.user.id,
        action="wecom.event_converted_to_follow_up",
        resource_type="wecom_callback_event",
        resource_id=str(event.id),
        changes={
            "customer_id": str(customer.id),
            "interaction_id": str(interaction.id),
            "task_id": str(task.id),
            "assignee_user_id": str(customer.owner_user_id),
        },
    )
    db.commit()
    return WeComProcessEventResponse(
        event_id=event.id,
        interaction_id=interaction.id,
        task_id=task.id,
        customer_id=customer.id,
        status="processed",
    )


@router.post("/events/{event_id}/sync-profile", response_model=WeComContactProfileResponse)
def sync_contact_profile(
    event_id: UUID,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> WeComContactProfileResponse:
    if not settings.wecom_contact_api_enabled:
        raise HTTPException(status_code=503, detail="WeCom customer-contact API is not configured")
    event = db.scalar(
        select(WeComCallbackEvent).where(
            WeComCallbackEvent.id == event_id,
            WeComCallbackEvent.organization_id == principal.organization.id,
        )
    )
    if event is None or not event.external_user_id_ciphertext:
        raise HTTPException(status_code=404, detail="Linked WeCom contact event not found")
    try:
        external_user_id = Fernet(settings.wecom_event_encryption_key.encode()).decrypt(
            event.external_user_id_ciphertext.encode()
        ).decode()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Unable to decrypt WeCom contact identifier") from exc

    external_hash = hashlib.sha256(external_user_id.encode()).hexdigest()
    link = db.scalar(
        select(WeComContactLink).where(
            WeComContactLink.organization_id == principal.organization.id,
            WeComContactLink.external_user_id_hash == external_hash,
        )
    )
    if link is None:
        raise HTTPException(status_code=409, detail="Link this WeCom contact to a CRM customer first")
    customer = db.scalar(
        select(Customer).where(
            Customer.id == link.customer_id,
            Customer.organization_id == principal.organization.id,
        )
    )
    if customer is None:
        raise HTTPException(status_code=404, detail="CRM customer not found")
    if principal.role == "sales" and customer.owner_user_id != principal.user.id:
        raise HTTPException(status_code=404, detail="CRM customer not found")
    if principal.role == "analyst":
        raise HTTPException(status_code=403, detail="Read-only role")

    try:
        data = WeComContactClient(settings.wecom_corp_id, settings.wecom_contact_secret).get_external_contact(
            external_user_id
        )
    except (WeComAPIError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Unable to synchronize WeCom customer profile") from exc

    contact = data["external_contact"]
    follow_users = []
    for item in data.get("follow_user", []):
        if not isinstance(item, dict):
            continue
        tags = []
        for tag in item.get("tags", []):
            if isinstance(tag, dict):
                tags.append({
                    key: tag[key]
                    for key in ("group_name", "tag_name", "tag_id", "type")
                    if key in tag
                })
        follow_users.append({
            key: item[key]
            for key in ("userid", "remark", "description", "createtime", "add_way", "state")
            if key in item
        } | {"tags": tags})

    profile = db.scalar(
        select(WeComContactProfile).where(
            WeComContactProfile.organization_id == principal.organization.id,
            WeComContactProfile.external_user_id_hash == external_hash,
        )
    )
    now = datetime.now(timezone.utc)
    values = {
        "customer_id": customer.id,
        "display_name": contact.get("name"),
        "position": contact.get("position"),
        "company_name": contact.get("corp_name"),
        "company_full_name": contact.get("corp_full_name"),
        "contact_type": contact.get("type"),
        "add_way": follow_users[0].get("add_way") if follow_users else None,
        "state": follow_users[0].get("state") if follow_users else None,
        "follow_users": follow_users,
        "synced_at": now,
    }
    if profile is None:
        profile = WeComContactProfile(
            organization_id=principal.organization.id,
            external_user_id_hash=external_hash,
            **values,
        )
        db.add(profile)
    else:
        for key, value in values.items():
            setattr(profile, key, value)

    write_audit(
        db,
        organization_id=principal.organization.id,
        actor_user_id=principal.user.id,
        action="wecom.contact_profile_synced",
        resource_type="wecom_contact_profile",
        resource_id=str(profile.id) if profile.id else external_hash,
        changes={"customer_id": str(customer.id), "external_user_hash": external_hash},
    )
    db.commit()
    db.refresh(profile)
    return WeComContactProfileResponse(
        external_user_hash=profile.external_user_id_hash,
        display_name=profile.display_name,
        position=profile.position,
        company_name=profile.company_name,
        company_full_name=profile.company_full_name,
        contact_type=profile.contact_type,
        add_way=profile.add_way,
        state=profile.state,
        follow_users=profile.follow_users,
        synced_at=profile.synced_at,
    )
