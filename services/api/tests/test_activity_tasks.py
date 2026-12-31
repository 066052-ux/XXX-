from datetime import datetime, timedelta, timezone
from uuid import UUID
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from cryptography.fernet import Fernet

from app.database import Base, get_db
from app.main import app
from app.models import Customer, FollowUpTask, Interaction, Membership, Organization, User, WeComCallbackEvent, WeComContactLink, WeComContactProfile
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
           "foreign_customer": foreign_customer.id, "foreign_org": foreign_org.id,
           "foreign_user": foreign_user.id}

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


def test_linked_wecom_event_creates_timeline_and_followup_task(crm, monkeypatch):
    client, ids = crm
    encryption_key = Fernet.generate_key().decode()
    monkeypatch.setattr(wecom_module.settings, "wecom_token", "callback-token")
    monkeypatch.setattr(wecom_module.settings, "wecom_encoding_aes_key", "A" * 43)
    monkeypatch.setattr(wecom_module.settings, "wecom_corp_id", "wx-corp")
    monkeypatch.setattr(wecom_module.settings, "wecom_organization_slug", "test-org")
    monkeypatch.setattr(wecom_module.settings, "wecom_event_encryption_key", encryption_key)

    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    external_id = "external-user-for-followup"
    external_hash = __import__("hashlib").sha256(external_id.encode()).hexdigest()
    encrypted_id = Fernet(encryption_key.encode()).encrypt(external_id.encode()).decode()
    event = WeComCallbackEvent(
        organization_id=ids["org"], event_hash="b" * 64,
        event_type="change_external_contact", change_type="add_external_contact",
        external_user_id_ciphertext=encrypted_id,
        received_at=datetime.now(timezone.utc), processing_status="linked",
    )
    db.add(event)
    db.flush()
    db.add(WeComContactLink(
        organization_id=ids["org"], external_user_id_hash=external_hash,
        external_user_id_ciphertext=encrypted_id, customer_id=ids["customer"],
        linked_by_user_id=ids["manager"],
    ))
    db.commit()
    event_id = event.id
    session_generator.close()

    response = client.post(
        f"/api/v1/integrations/wecom/events/{event_id}/create-follow-up",
        headers=auth(ids["manager"], ids["org"]),
        json={
            "due_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            "task_title": "联系客户确认尊界 S800 试驾",
            "priority": "high",
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "processed"

    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    interaction = db.get(Interaction, UUID(result["interaction_id"]))
    task = db.get(FollowUpTask, UUID(result["task_id"]))
    processed_event = db.get(WeComCallbackEvent, event_id)
    assert interaction.channel == "wechat"
    assert interaction.direction == "internal"
    assert "不代表已获取聊天正文" in interaction.summary
    assert task.assignee_user_id == ids["sales"]
    assert task.priority == "high"
    assert processed_event.processing_status == "processed"
    session_generator.close()

    repeated = client.post(
        f"/api/v1/integrations/wecom/events/{event_id}/create-follow-up",
        headers=auth(ids["manager"], ids["org"]),
        json={"due_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()},
    )
    assert repeated.status_code == 409


def test_sales_can_sync_linked_wecom_contact_profile(crm, monkeypatch):
    client, ids = crm
    encryption_key = Fernet.generate_key().decode()
    monkeypatch.setattr(wecom_module.settings, "wecom_token", "callback-token")
    monkeypatch.setattr(wecom_module.settings, "wecom_encoding_aes_key", "A" * 43)
    monkeypatch.setattr(wecom_module.settings, "wecom_corp_id", "wx-corp")
    monkeypatch.setattr(wecom_module.settings, "wecom_organization_slug", "test-org")
    monkeypatch.setattr(wecom_module.settings, "wecom_event_encryption_key", encryption_key)
    monkeypatch.setattr(wecom_module.settings, "wecom_contact_secret", "contact-secret")
    monkeypatch.setattr(
        wecom_module.WeComContactClient,
        "get_external_contact",
        lambda self, external_user_id: {
            "external_contact": {
                "external_userid": external_user_id,
                "name": "客户展示名",
                "position": "采购负责人",
                "corp_name": "示例企业",
                "corp_full_name": "示例企业有限公司",
                "type": 2,
                "gender": 1,
                "unionid": "must-not-be-stored",
            },
            "follow_user": [{
                "userid": "sales-01",
                "remark": "李总",
                "description": "关注 S800 试驾",
                "createtime": 1700000000,
                "add_way": 1,
                "state": "showroom-qrcode",
                "remark_mobiles": ["13800000000"],
                "tags": [{"group_name": "车型", "tag_name": "S800", "tag_id": "tag-1", "type": 1}],
            }],
        },
    )
    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    external_id = "external-user-profile"
    encrypted_id = Fernet(encryption_key.encode()).encrypt(external_id.encode()).decode()
    event = WeComCallbackEvent(
        organization_id=ids["org"], event_hash="c" * 64,
        event_type="change_external_contact", change_type="add_external_contact",
        external_user_id_ciphertext=encrypted_id,
        received_at=datetime.now(timezone.utc), processing_status="linked",
    )
    db.add(event)
    db.flush()
    db.add(WeComContactLink(
        organization_id=ids["org"],
        external_user_id_hash=__import__("hashlib").sha256(external_id.encode()).hexdigest(),
        external_user_id_ciphertext=encrypted_id,
        customer_id=ids["customer"],
        linked_by_user_id=ids["manager"],
    ))
    db.commit()
    event_id = event.id
    session_generator.close()

    response = client.post(
        f"/api/v1/integrations/wecom/events/{event_id}/sync-profile",
        headers=auth(ids["sales"], ids["org"]),
    )
    assert response.status_code == 200, response.text
    profile = response.json()
    assert profile["display_name"] == "客户展示名"
    assert profile["company_name"] == "示例企业"
    assert profile["follow_users"][0]["tags"][0]["tag_name"] == "S800"
    assert "13800000000" not in response.text
    assert "must-not-be-stored" not in response.text

    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    stored = db.query(WeComContactProfile).filter_by(organization_id=ids["org"]).one()
    assert stored.customer_id == ids["customer"]
    assert stored.display_name == "客户展示名"
    assert "remark_mobiles" not in str(stored.follow_users)
    session_generator.close()


def test_customer_intelligence_returns_facts_unknowns_and_safe_actions(crm):
    client, ids = crm
    response = client.get(
        f"/api/v1/customers/{ids['customer']}/intelligence",
        headers=auth(ids["sales"], ids["org"]),
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["analysis_mode"] == "deterministic_evidence_rules"
    assert result["conversion_probability"] is None
    assert any("意向车型" in item for item in result["unknowns"])
    assert any("预算范围" in item for item in result["unknowns"])
    assert any("购车时间" in item for item in result["unknowns"])
    assert any("职业或企业职位推断支付能力" in item["reason"] for item in result["next_actions"])
    assert any("不输出成交概率" in item for item in result["limitations"])


def test_customer_intelligence_obeys_sales_and_tenant_scope(crm):
    client, ids = crm
    sales_headers = auth(ids["sales"], ids["org"])
    hidden_team_customer = client.get(
        f"/api/v1/customers/{ids['manager_customer']}/intelligence",
        headers=sales_headers,
    )
    hidden_foreign_customer = client.get(
        f"/api/v1/customers/{ids['foreign_customer']}/intelligence",
        headers=sales_headers,
    )
    assert hidden_team_customer.status_code == 404
    assert hidden_foreign_customer.status_code == 404


def test_conversation_analysis_extracts_explicit_objections_and_drafts_reply(crm):
    client, ids = crm
    response = client.post(
        f"/api/v1/customers/{ids['customer']}/conversation-analysis",
        headers=auth(ids["sales"], ids["org"]),
        json={
            "channel": "wechat",
            "conversation_text": "客户说价格有点贵，想了解优惠和落地价，也想安排试驾。",
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert "价格顾虑" in result["objections"]
    assert {item["category"] for item in result["evidence"]} >= {"price", "test_drive"}
    assert result["persisted"] is False
    assert "不准确的信息" in result["reply_draft"]
    assert any("不保存原始沟通文本" in item for item in result["limitations"])


def test_conversation_analysis_obeys_customer_scope_and_does_not_persist(crm):
    client, ids = crm
    headers = auth(ids["sales"], ids["org"])
    hidden = client.post(
        f"/api/v1/customers/{ids['manager_customer']}/conversation-analysis",
        headers=headers,
        json={"conversation_text": "客户想了解价格"},
    )
    assert hidden.status_code == 404
    allowed = client.post(
        f"/api/v1/customers/{ids['customer']}/conversation-analysis",
        headers=headers,
        json={"conversation_text": "客户想了解尊界车型"},
    )
    assert allowed.status_code == 200
    timeline = client.get(
        f"/api/v1/customers/{ids['customer']}/interactions",
        headers=headers,
    )
    assert timeline.status_code == 200
    assert timeline.json() == []


def test_conversation_analysis_redacts_personal_identifiers_from_evidence(crm):
    client, ids = crm
    headers = auth(ids["sales"], ids["org"])
    response = client.post(
        f"/api/v1/customers/{ids['customer']}/conversation-analysis",
        headers=headers,
        json={
            "conversation_text": (
                "客户13800138000表示价格有点贵；"
                "邮箱 buyer@example.com 并询问配置；"
                "证件号 11010519491231002X 想预约试驾。"
            ),
        },
    )
    assert response.status_code == 200, response.text
    serialized = response.text
    assert "13800138000" not in serialized
    assert "buyer@example.com" not in serialized
    assert "11010519491231002X" not in serialized
    assert "[手机号已脱敏]" in serialized
    assert "[邮箱已脱敏]" in serialized
    assert "[证件号已脱敏]" in serialized


def test_product_knowledge_requires_review_before_sales_can_use_it(crm):
    client, ids = crm
    manager_headers = auth(ids["manager"], ids["org"])
    sales_headers = auth(ids["sales"], ids["org"])
    payload = {
        "model_name": "S800",
        "version_name": "待核验版本",
        "category": "specification",
        "fact_key": "wheelbase",
        "fact_value": "示例待核验值",
        "source_url": "https://hima.auto/",
        "source_title": "尊界官方网站",
        "source_type": "official",
    }
    created = client.post("/api/v1/product-knowledge", headers=manager_headers, json=payload)
    assert created.status_code == 201, created.text
    entry_id = created.json()["id"]
    assert created.json()["verification_status"] == "pending"

    # Pending facts must never be presented as usable product knowledge to sales.
    assert client.get("/api/v1/product-knowledge", headers=sales_headers).json() == []

    verified = client.post(
        f"/api/v1/product-knowledge/{entry_id}/verify",
        headers=manager_headers,
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["verification_status"] == "verified"

    visible = client.get("/api/v1/product-knowledge?model_name=S800", headers=sales_headers)
    assert visible.status_code == 200
    assert len(visible.json()) == 1
    assert visible.json()[0]["fact_value"] == "示例待核验值"


def test_product_knowledge_rejects_unapproved_official_domains_and_sales_writes(crm):
    client, ids = crm
    manager_headers = auth(ids["manager"], ids["org"])
    sales_headers = auth(ids["sales"], ids["org"])
    payload = {
        "model_name": "S800",
        "category": "price",
        "fact_key": "retail_price",
        "fact_value": "不应被接受的价格",
        "source_url": "https://example.com/fake-price",
        "source_title": "伪造来源",
        "source_type": "official",
    }
    rejected = client.post("/api/v1/product-knowledge", headers=manager_headers, json=payload)
    assert rejected.status_code == 422
    forbidden = client.post("/api/v1/product-knowledge", headers=sales_headers, json=payload)
    assert forbidden.status_code == 403


def test_customer_stage_transition_follows_sales_pipeline_and_is_audited(crm):
    client, ids = crm
    headers = auth(ids["sales"], ids["org"])
    first = client.post(
        f"/api/v1/customers/{ids['customer']}/stage",
        headers=headers,
        json={"stage": "contacted"},
    )
    assert first.status_code == 200, first.text
    assert first.json()["stage"] == "contacted"

    second = client.post(
        f"/api/v1/customers/{ids['customer']}/stage",
        headers=headers,
        json={"stage": "qualified"},
    )
    assert second.status_code == 200, second.text
    assert second.json()["stage"] == "qualified"


def test_customer_stage_transition_rejects_skipping_pipeline_stages(crm):
    client, ids = crm
    response = client.post(
        f"/api/v1/customers/{ids['customer']}/stage",
        headers=auth(ids["sales"], ids["org"]),
        json={"stage": "won"},
    )
    assert response.status_code == 409
    assert "Invalid customer stage transition" in response.json()["detail"]


def test_customer_stage_transition_is_read_only_for_analyst(crm):
    client, ids = crm
    response = client.post(
        f"/api/v1/customers/{ids['customer']}/stage",
        headers=auth(ids["analyst"], ids["org"]),
        json={"stage": "contacted"},
    )
    assert response.status_code == 403


def test_customer_stage_transition_rejects_terminal_stage_reopening(crm):
    client, ids = crm
    headers = auth(ids["sales"], ids["org"])
    # Move through the permitted path to a terminal lost state.
    for stage in ("contacted", "qualified", "lost"):
        response = client.post(
            f"/api/v1/customers/{ids['customer']}/stage",
            headers=headers,
            json={"stage": stage},
        )
        assert response.status_code == 200, response.text
    reopened = client.post(
        f"/api/v1/customers/{ids['customer']}/stage",
        headers=headers,
        json={"stage": "contacted"},
    )
    assert reopened.status_code == 409



def test_customer_update_cannot_bypass_stage_transition_endpoint(crm):
    client, ids = crm
    response = client.patch(
        f"/api/v1/customers/{ids['customer']}",
        headers=auth(ids["sales"], ids["org"]),
        json={"stage": "won"},
    )
    assert response.status_code == 409
    assert "dedicated customer stage transition endpoint" in response.json()["detail"]


def test_stage_change_generates_followup_for_customer_owner(crm):
    client, ids = crm
    response = client.post(
        f"/api/v1/customers/{ids['customer']}/stage",
        headers=auth(ids["sales"], ids["org"]), json={"stage": "contacted"},
    )
    assert response.status_code == 200, response.text
    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    tasks = db.query(FollowUpTask).filter_by(customer_id=ids["customer"]).all()
    assert len(tasks) == 1
    assert tasks[0].assignee_user_id == ids["sales"]
    assert tasks[0].title == "尊界销售自动跟进：首次需求确认"
    assert tasks[0].status == "open"
    due_at = tasks[0].due_at
    if due_at.tzinfo is None:
        due_at = due_at.replace(tzinfo=timezone.utc)
    assert datetime.now(timezone.utc) < due_at <= datetime.now(timezone.utc) + timedelta(hours=24, minutes=1)
    session_generator.close()


def test_stage_reentry_does_not_duplicate_open_followup(crm):
    client, ids = crm
    headers = auth(ids["sales"], ids["org"])
    for stage in ("contacted", "new", "contacted"):
        response = client.post(
            f"/api/v1/customers/{ids['customer']}/stage",
            headers=headers, json={"stage": stage},
        )
        assert response.status_code == 200, response.text
    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    tasks = db.query(FollowUpTask).filter_by(customer_id=ids["customer"]).all()
    assert len(tasks) == 1
    session_generator.close()


def test_terminal_stage_does_not_generate_followup(crm):
    client, ids = crm
    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    customer = db.get(Customer, ids["customer"])
    customer.stage = "qualified"
    db.commit()
    session_generator.close()
    response = client.post(
        f"/api/v1/customers/{ids['customer']}/stage",
        headers=auth(ids["sales"], ids["org"]), json={"stage": "lost"},
    )
    assert response.status_code == 200, response.text
    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    assert db.query(FollowUpTask).filter_by(customer_id=ids["customer"]).count() == 0
    session_generator.close()


def test_task_overview_reports_overdue_due_today_and_stale_customers(crm):
    client, ids = crm
    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    customer = db.get(Customer, ids["customer"])
    customer.created_at = datetime.now(timezone.utc) - timedelta(days=5)
    db.add_all([
        FollowUpTask(
            organization_id=ids["org"], customer_id=ids["customer"],
            assignee_user_id=ids["sales"], created_by_user_id=ids["sales"],
            title="已逾期回访", due_at=datetime.now(timezone.utc) - timedelta(hours=2),
            status="open", priority="high",
        ),
        FollowUpTask(
            organization_id=ids["org"], customer_id=ids["customer"],
            assignee_user_id=ids["sales"], created_by_user_id=ids["sales"],
            title="今日试驾确认", due_at=datetime.now(timezone.utc) + timedelta(hours=2),
            status="in_progress", priority="normal",
        ),
    ])
    db.commit()
    session_generator.close()

    response = client.get(
        "/api/v1/tasks/overview",
        headers=auth(ids["sales"], ids["org"]),
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["overdue_count"] == 1
    assert result["due_today_count"] == 1
    assert result["stale_customer_count"] == 1
    assert result["overdue_tasks"][0]["title"] == "已逾期回访"
    assert result["due_today_tasks"][0]["title"] == "今日试驾确认"
    assert result["stale_customers"][0]["customer_id"] == str(ids["customer"])
    assert result["stale_days_threshold"] == 3
    assert any("不会修改任务状态" in item for item in result["limitations"])


def test_task_overview_respects_sales_customer_and_tenant_scope(crm):
    client, ids = crm
    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    db.add_all([
        FollowUpTask(
            organization_id=ids["org"], customer_id=ids["manager_customer"],
            assignee_user_id=ids["manager"], created_by_user_id=ids["manager"],
            title="经理客户任务", due_at=datetime.now(timezone.utc) - timedelta(hours=1),
            status="open", priority="high",
        ),
        FollowUpTask(
            organization_id=ids["foreign_org"], customer_id=ids["foreign_customer"],
            assignee_user_id=ids["foreign_user"], created_by_user_id=ids["foreign_user"],
            title="其他组织任务", due_at=datetime.now(timezone.utc) - timedelta(hours=1),
            status="open", priority="high",
        ),
    ])
    db.commit()
    session_generator.close()

    sales_response = client.get(
        "/api/v1/tasks/overview",
        headers=auth(ids["sales"], ids["org"]),
    )
    assert sales_response.status_code == 200, sales_response.text
    assert all(item["title"] != "经理客户任务" for item in sales_response.json()["overdue_tasks"])

    manager_response = client.get(
        "/api/v1/tasks/overview",
        headers=auth(ids["manager"], ids["org"]),
    )
    assert manager_response.status_code == 200, manager_response.text
    titles = {item["title"] for item in manager_response.json()["overdue_tasks"]}
    assert "经理客户任务" in titles
    assert "其他组织任务" not in titles


def test_task_overview_ranks_customers_with_explainable_operational_score(crm):
    client, ids = crm
    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    customer = db.get(Customer, ids["customer"])
    customer.stage = "test_drive"
    customer.preferred_model = None
    customer.budget_note = None
    customer.purchase_timeline = None
    customer.created_at = datetime.now(timezone.utc) - timedelta(days=6)
    db.commit()
    session_generator.close()

    response = client.get(
        "/api/v1/tasks/overview",
        headers=auth(ids["sales"], ids["org"]),
    )
    assert response.status_code == 200, response.text
    result = response.json()
    ranked = result["priority_customers"]
    assert ranked[0]["customer_id"] == str(ids["customer"])
    assert ranked[0]["priority"] == "high"
    assert ranked[0]["priority_score"] >= 50
    assert any("意向车型尚未确认" in reason for reason in ranked[0]["reasons"])
    assert any("预算信息尚未记录" in reason for reason in ranked[0]["reasons"])
    assert any("购车时间尚未确认" in reason for reason in ranked[0]["reasons"])
    assert any("不是成交概率" in item for item in result["limitations"])


def test_daily_sales_plan_prioritizes_overdue_and_today_tasks_and_scopes_customers(crm):
    client, ids = crm
    session_generator = app.dependency_overrides[get_db]()
    db = next(session_generator)
    db.add_all([
        FollowUpTask(
            organization_id=ids["org"], customer_id=ids["customer"],
            assignee_user_id=ids["sales"], created_by_user_id=ids["sales"],
            title="今日客户回访", due_at=datetime.now(timezone.utc) + timedelta(hours=1),
            status="open", priority="high",
        ),
        FollowUpTask(
            organization_id=ids["org"], customer_id=ids["customer"],
            assignee_user_id=ids["sales"], created_by_user_id=ids["sales"],
            title="逾期试驾回访", due_at=datetime.now(timezone.utc) - timedelta(hours=1),
            status="open", priority="urgent",
        ),
    ])
    db.commit()
    session_generator.close()

    response = client.get(
        "/api/v1/tasks/daily-plan",
        headers=auth(ids["sales"], ids["org"]),
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["task_count"] == 2
    assert result["task_items"][0]["title"] == "逾期试驾回访"
    assert result["task_items"][0]["urgency"] == "overdue"
    assert result["task_items"][1]["title"] == "今日客户回访"
    assert result["task_items"][1]["urgency"] == "due_today"
    assert result["customer_focus"][0]["customer_id"] == str(ids["customer"])
    assert result["customer_focus"][0]["recommended_action"]
    assert all(item["customer_id"] != str(ids["manager_customer"]) for item in result["customer_focus"])
    assert all(item["customer_id"] != str(ids["foreign_customer"]) for item in result["customer_focus"])
    assert any("只读" in item for item in result["limitations"])


def test_follow_up_result_records_timeline_completes_task_and_creates_next_task(crm):
    client, ids = crm
    headers = auth(ids["sales"], ids["org"])
    created = client.post(
        f"/api/v1/customers/{ids['customer']}/tasks",
        headers=headers,
        json={
            "title": "首次需求确认",
            "due_at": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
            "priority": "normal",
        },
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]

    response = client.post(
        f"/api/v1/customers/{ids['customer']}/follow-up-results",
        headers=headers,
        json={
            "channel": "wechat",
            "direction": "outbound",
            "outcome": "interested",
            "summary": "已联系客户，客户确认重点关注 S800 后排乘坐体验。",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "task_id": task_id,
            "next_stage": "contacted",
            "next_task_title": "补齐预算与购车时间",
            "next_task_due_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            "next_task_priority": "high",
        },
    )
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["outcome"] == "interested"
    assert result["customer_stage"] == "contacted"
    assert result["completed_task_id"] == task_id
    assert result["next_task_id"]

    timeline = client.get(
        f"/api/v1/customers/{ids['customer']}/interactions",
        headers=headers,
    )
    assert timeline.status_code == 200
    assert len(timeline.json()) == 1
    assert "S800" in timeline.json()[0]["summary"]

    tasks = client.get("/api/v1/tasks?status=open", headers=headers).json()
    assert len(tasks) == 1
    assert tasks[0]["id"] == result["next_task_id"]
    assert tasks[0]["title"] == "补齐预算与购车时间"
    assert tasks[0]["priority"] == "high"
    completed = client.get("/api/v1/tasks?status=completed", headers=headers).json()
    assert len(completed) == 1
    assert completed[0]["id"] == task_id


def test_follow_up_result_rejects_invalid_stage_and_cross_customer_task(crm):
    client, ids = crm
    headers = auth(ids["sales"], ids["org"])
    invalid_stage = client.post(
        f"/api/v1/customers/{ids['customer']}/follow-up-results",
        headers=headers,
        json={
            "channel": "wechat",
            "direction": "outbound",
            "outcome": "interested",
            "summary": "客户有兴趣。",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "next_stage": "won",
        },
    )
    assert invalid_stage.status_code == 409

    foreign_task = client.post(
        f"/api/v1/customers/{ids['customer']}/follow-up-results",
        headers=headers,
        json={
            "channel": "wechat",
            "direction": "outbound",
            "outcome": "connected",
            "summary": "不应绑定其他客户任务。",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "task_id": str(uuid4()),
        },
    )
    assert foreign_task.status_code == 404


def test_analyst_cannot_record_follow_up_result(crm):
    client, ids = crm
    response = client.post(
        f"/api/v1/customers/{ids['customer']}/follow-up-results",
        headers=auth(ids["analyst"], ids["org"]),
        json={
            "channel": "wechat",
            "direction": "outbound",
            "outcome": "connected",
            "summary": "只读角色不应写入。",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert response.status_code == 403
