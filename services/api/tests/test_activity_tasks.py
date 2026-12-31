from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from cryptography.fernet import Fernet

from app.database import Base, get_db
from app.main import app
from app.models import Customer, FollowUpTask, Interaction, Membership, Organization, User, WeComCallbackEvent, WeComContactLink
import app.routers.wecom as wecom_module
from app.security import create_access_token, hash_password


@pytest.fixture()
def crm():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    db = TestingSession()
    org = Organization(name="Test Org", slug=f"org-{uuid4().hex[:8]}")
    db.add(org)
    db.flush()
    sales = User(email=f"sales-{uuid4().hex[:8]}@example.test", display_name="Sales",
                 password_hash=hash_password("Strong-Password-123!"))
    manager = User(email=f"manager-{uuid4().hex[:8]}@example.test", display_name="Manager",
                   password_hash=hash_password("Strong-Password-123!"))
    analyst = User(email=f"analyst-{uuid4().hex[:8]}@example.test", display_name="Analyst",
                   password_hash=hash_password("Strong-Password-123!"))
    db.add_all([sales, manager, analyst])
    db.flush()
    db.add_all([
        Membership(organization_id=org.id, user_id=sales.id, role="sales"),
        Membership(organization_id=org.id, user_id=manager.id, role="manager"),
        Membership(organization_id=org.id, user_id=analyst.id, role="analyst"),
    ])
    customer = Customer(organization_id=org.id, owner_user_id=sales.id, name="测试客户")
    manager_customer = Customer(organization_id=org.id, owner_user_id=manager.id, name="经理客户")
    foreign_org = Organization(name="Foreign Org", slug=f"foreign-{uuid4().hex[:8]}")
    db.add(foreign_org)
    db.flush()
    foreign_user = User(email=f"foreign-{uuid4().hex[:8]}@example.test", display_name="Foreign",
                        password_hash=hash_password("Strong-Password-123!"))
    db.add(foreign_user)
    db.flush()
    foreign_customer = Customer(organization_id=foreign_org.id, owner_user_id=foreign_user.id, name="其他组织客户")
    db.add_all([customer, manager_customer, foreign_customer])
    db.flush()
    manager_task = FollowUpTask(
        organization_id=org.id, customer_id=manager_customer.id,
        assignee_user_id=manager.id, created_by_user_id=manager.id,
        title="经理客户跟进", due_at=datetime.now(timezone.utc) + timedelta(days=1),
        status="open", priority="normal",
    )
    manager_interaction = Interaction(
        organization_id=org.id, customer_id=manager_customer.id,
        owner_user_id=manager.id, created_by_user_id=manager.id,
        channel="phone", direction="outbound", summary="经理客户电话沟通",
        occurred_at=datetime.now(timezone.utc),
    )
    db.add_all([manager_task, manager_interaction])
    db.commit()
    ids = {"org": org.id, "sales": sales.id, "manager": manager.id,
           "analyst": analyst.id, "customer": customer.id, "manager_customer": manager_customer.id,
           "foreign_customer": foreign_customer.id}

    def override_get_db():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, ids
    app.dependency_overrides.clear()
    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def auth(user_id, org_id):
    return {"Authorization": f"Bearer {create_access_token(user_id, org_id)}"}


def test_sales_can_add_interaction_and_read_timeline(crm):
    client, ids = crm
    headers = auth(ids["sales"], ids["org"])
    response = client.post(f"/api/v1/customers/{ids['customer']}/interactions", headers=headers, json={
        "channel": "wechat", "direction": "inbound",
        "summary": "客户询问尊界 S800 试驾安排",
        "occurred_at": datetime.now(timezone.utc).isoformat()
    })
    assert response.status_code == 201, response.text
    assert response.json()["channel"] == "wechat"
    timeline = client.get(f"/api/v1/customers/{ids['customer']}/interactions", headers=headers)
    assert timeline.status_code == 200
    assert len(timeline.json()) == 1


def test_sales_task_lifecycle_and_scope(crm):
    client, ids = crm
    headers = auth(ids["sales"], ids["org"])
    created = client.post(f"/api/v1/customers/{ids['customer']}/tasks", headers=headers, json={
        "title": "邀约客户试驾", "due_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        "priority": "high"
    })
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]
    assert created.json()["assignee_user_id"] == str(ids["sales"])
    completed = client.patch(f"/api/v1/tasks/{task_id}", headers=headers, json={"status": "completed"})
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert completed.json()["completed_at"] is not None
    assert len(client.get("/api/v1/tasks?status=completed", headers=headers).json()) == 1


def test_analyst_is_read_only(crm):
    client, ids = crm
    headers = auth(ids["analyst"], ids["org"])
    response = client.post(f"/api/v1/customers/{ids['customer']}/tasks", headers=headers, json={
        "title": "不应创建", "due_at": datetime.now(timezone.utc).isoformat()
    })
    assert response.status_code == 403


def test_sales_cannot_assign_task_to_another_user(crm):
    client, ids = crm
    headers = auth(ids["sales"], ids["org"])
    response = client.post(f"/api/v1/customers/{ids['customer']}/tasks", headers=headers, json={
        "title": "越权分配", "due_at": datetime.now(timezone.utc).isoformat(),
        "assignee_user_id": str(ids["manager"])
    })
    assert response.status_code == 403


def test_cross_organization_customer_is_hidden(crm):
    client, ids = crm
    response = client.get(f"/api/v1/customers/{ids['foreign_customer']}/interactions",
                          headers=auth(ids["sales"], ids["org"]))
    assert response.status_code == 404


def test_workbench_summary_is_scoped_and_returns_core_metrics(crm):
    client, ids = crm
    headers = auth(ids["sales"], ids["org"])
    response = client.get("/api/v1/workbench/summary", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["timezone"] == "Asia/Shanghai"
    assert data["customer_count"] == 1
    assert data["customers_by_stage"] == {"new": 1}
    assert data["open_task_count"] == 0
    assert data["overdue_task_count"] == 0
    assert data["upcoming_tasks"] == []
    assert data["recent_interactions"] == []
    task_list = client.get("/api/v1/tasks", headers=headers)
    assert task_list.status_code == 200
    assert task_list.json() == []


def test_manager_workbench_includes_team_activity(crm):
    client, ids = crm
    headers = auth(ids["manager"], ids["org"])
    response = client.get("/api/v1/workbench/summary", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["customer_count"] == 2
    assert data["open_task_count"] == 1
    assert len(data["upcoming_tasks"]) == 1
    assert len(data["recent_interactions"]) == 1


def test_manager_can_link_wecom_event_to_customer(crm, monkeypatch):
    client, ids = crm
    encryption_key = Fernet.generate_key().decode()
    monkeypatch.setattr(wecom_module.settings, "wecom_token", "callback-token")
    monkeypatch.setattr(wecom_module.settings, "wecom_encoding_aes_key", "A" * 43)
    monkeypatch.setattr(wecom_module.settings, "wecom_corp_id", "wx-corp")
    monkeypatch.setattr(wecom_module.settings, "wecom_organization_slug", "test-org")
    monkeypatch.setattr(wecom_module.settings, "wecom_event_encryption_key", encryption_key)

    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    event = WeComCallbackEvent(
        organization_id=ids["org"],
        event_hash="a" * 64,
        event_type="change_external_contact",
        change_type="add_external_contact",
        external_user_id_ciphertext=Fernet(encryption_key.encode()).encrypt(b"external-user-1").decode(),
        received_at=datetime.now(timezone.utc),
        processing_status="received",
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    event_id = event.id
    session_generator.close()

    headers = auth(ids["manager"], ids["org"])
    response = client.post(
        f"/api/v1/integrations/wecom/events/{event_id}/link-customer",
        headers=headers,
        json={"customer_id": str(ids["customer"])},
    )
    assert response.status_code == 200, response.text
    assert response.json()["linked"] is True

    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    link = db.query(WeComContactLink).filter_by(organization_id=ids["org"]).one()
    assert link.customer_id == ids["customer"]
    linked_event = db.get(WeComCallbackEvent, event_id)
    assert linked_event.processing_status == "linked"
    session_generator.close()


def test_sales_cannot_read_wecom_event_inbox(crm):
    client, ids = crm
    response = client.get(
        "/api/v1/integrations/wecom/events",
        headers=auth(ids["sales"], ids["org"]),
    )
    assert response.status_code == 403
