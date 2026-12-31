from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import Membership, Organization, User
from app.security import create_access_token, hash_password


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    db = session_factory()
    org = Organization(name="Knowledge Test", slug=f"knowledge-{uuid4().hex[:8]}")
    manager = User(email=f"manager-{uuid4().hex[:8]}@example.test", display_name="Manager",
                   password_hash=hash_password("Strong-Password-123!"))
    sales = User(email=f"sales-{uuid4().hex[:8]}@example.test", display_name="Sales",
                 password_hash=hash_password("Strong-Password-123!"))
    db.add_all([org, manager, sales])
    db.flush()
    db.add_all([
        Membership(organization_id=org.id, user_id=manager.id, role="manager"),
        Membership(organization_id=org.id, user_id=sales.id, role="sales"),
    ])
    db.commit()
    ids = {"org": org.id, "manager": manager.id, "sales": sales.id}

    def override_get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    return engine, db, ids


def _auth(user_id, org_id):
    return {"Authorization": f"Bearer {create_access_token(user_id, org_id)}"}


def test_product_knowledge_requires_manager_and_manual_verification():
    engine, db, ids = _setup()
    try:
        with TestClient(app) as client:
            payload = {
                "model_name": "尊界 S800",
                "version_name": "待官方核验版本",
                "category": "product",
                "fact_key": "test_fact",
                "fact_value": "仅用于测试的待核验内容",
                "source_url": "https://hima.auto/zunjie/",
                "source_title": "尊界官方页面",
                "source_type": "official",
            }
            denied = client.post("/api/v1/product-knowledge", headers=_auth(ids["sales"], ids["org"]), json=payload)
            assert denied.status_code == 403

            created = client.post("/api/v1/product-knowledge", headers=_auth(ids["manager"], ids["org"]), json=payload)
            assert created.status_code == 201, created.text
            entry = created.json()
            assert entry["verification_status"] == "pending"

            visible = client.get("/api/v1/product-knowledge", headers=_auth(ids["sales"], ids["org"]))
            assert visible.status_code == 200
            assert visible.json() == []

            verified = client.post(
                f"/api/v1/product-knowledge/{entry['id']}/verify",
                headers=_auth(ids["manager"], ids["org"]),
            )
            assert verified.status_code == 200, verified.text
            assert verified.json()["verification_status"] == "verified"

            visible = client.get("/api/v1/product-knowledge?model_name=尊界%20S800",
                                 headers=_auth(ids["sales"], ids["org"]))
            assert visible.status_code == 200
            assert len(visible.json()) == 1
            assert visible.json()[0]["fact_value"] == "仅用于测试的待核验内容"

            comparison = client.get(
                "/api/v1/product-knowledge/compare?model_name=尊界%20S800",
                headers=_auth(ids["sales"], ids["org"]),
            )
            assert comparison.status_code == 200, comparison.text
            assert comparison.json()["versions"][0]["version_name"] == "待官方核验版本"
            assert comparison.json()["versions"][0]["facts"][0]["fact_key"] == "test_fact"
    finally:
        app.dependency_overrides.clear()
        db.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_product_knowledge_rejects_unapproved_official_domain():
    engine, db, ids = _setup()
    try:
        with TestClient(app) as client:
            payload = {
                "model_name": "尊界 S800",
                "category": "product",
                "fact_key": "fake_fact",
                "fact_value": "不可验证",
                "source_url": "https://hima.auto.attacker.example/fake",
                "source_title": "伪造来源",
                "source_type": "official",
            }
            response = client.post("/api/v1/product-knowledge", headers=_auth(ids["manager"], ids["org"]), json=payload)
            assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()
        db.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_product_knowledge_expired_entry_cannot_be_verified():
    engine, db, ids = _setup()
    try:
        with TestClient(app) as client:
            payload = {
                "model_name": "尊界 S800",
                "category": "product",
                "fact_key": "expired_fact",
                "fact_value": "过期测试内容",
                "source_url": "https://hima.auto/zunjie/",
                "source_title": "尊界官方页面",
                "source_type": "official",
                "valid_until": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            }
            created = client.post("/api/v1/product-knowledge", headers=_auth(ids["manager"], ids["org"]), json=payload)
            assert created.status_code == 201, created.text
            response = client.post(
                f"/api/v1/product-knowledge/{created.json()['id']}/verify",
                headers=_auth(ids["manager"], ids["org"]),
            )
            assert response.status_code == 409
    finally:
        app.dependency_overrides.clear()
        db.close()
        Base.metadata.drop_all(engine)
        engine.dispose()
