import hashlib
from datetime import datetime, timezone

from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.integrations.wecom_crypto import (
    WeComPayloadError,
    decrypt_echo,
    decrypt_message,
    parse_xml_message,
    verify_signature,
)
from app.models import Organization, WeComCallbackEvent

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

    if event.get("ToUserName") != settings.wecom_corp_id:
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
        event_type=event.get("Event") or event.get("MsgType") or "unknown",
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
