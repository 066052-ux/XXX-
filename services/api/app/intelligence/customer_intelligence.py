from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.models import Customer, Interaction, WeComContactProfile


def build_customer_intelligence(
    customer: Customer,
    interactions: list[Interaction],
    profile: WeComContactProfile | None,
) -> dict[str, Any]:
    """Return evidence-led CRM facts and safe next-step prompts; never predict conversion."""
    facts: list[dict[str, str]] = []
    unknowns: list[str] = []
    next_actions: list[dict[str, str]] = []

    facts.append({"field": "customer_name", "value": customer.name, "source": "CRM"})
    facts.append({"field": "sales_stage", "value": customer.stage, "source": "CRM"})
    if customer.preferred_model:
        facts.append({"field": "preferred_model", "value": customer.preferred_model, "source": "CRM"})
    else:
        unknowns.append("客户尚未确认意向车型")
        next_actions.append({
            "priority": "high",
            "action": "确认客户关注的尊界车型及具体版本",
            "reason": "CRM 尚无已确认的意向车型",
        })

    if customer.budget_note:
        facts.append({"field": "budget_note", "value": customer.budget_note, "source": "CRM"})
    else:
        unknowns.append("预算范围尚未记录")
        next_actions.append({
            "priority": "normal",
            "action": "通过开放式问题了解预算区间及付款偏好",
            "reason": "CRM 尚无预算记录；不得根据职业或企业职位推断支付能力",
        })

    if customer.purchase_timeline:
        facts.append({"field": "purchase_timeline", "value": customer.purchase_timeline, "source": "CRM"})
    else:
        unknowns.append("购车时间尚未确认")
        next_actions.append({
            "priority": "high",
            "action": "确认计划购车时间及影响决策的关键节点",
            "reason": "CRM 尚无购车时间记录",
        })

    if profile is not None:
        for field, value in (
            ("wechat_display_name", profile.display_name),
            ("company_name", profile.company_name),
            ("company_position", profile.position),
        ):
            if value:
                facts.append({"field": field, "value": value, "source": "企业微信客户资料"})
        facts.append({
            "field": "wecom_profile_synced_at",
            "value": profile.synced_at.isoformat(),
            "source": "企业微信客户资料",
        })

    latest_interaction = max(interactions, key=lambda item: item.occurred_at, default=None)
    if latest_interaction is None:
        unknowns.append("尚无 CRM 沟通记录")
        next_actions.append({
            "priority": "high",
            "action": "完成首次有效沟通并记录客户明确表达",
            "reason": "客户时间线中没有沟通记录",
        })
        last_interaction_at = None
    else:
        last_interaction_at = latest_interaction.occurred_at.isoformat()
        facts.append({
            "field": "last_interaction",
            "value": f"{latest_interaction.channel}/{latest_interaction.direction}",
            "source": "CRM 沟通时间线",
        })

    if not customer.notes:
        unknowns.append("客户需求、顾虑及决策链尚无结构化备注")
        next_actions.append({
            "priority": "normal",
            "action": "补充客户使用场景、核心顾虑和共同决策人信息",
            "reason": "CRM 客户备注为空",
        })

    return {
        "customer_id": str(customer.id),
        "stage": customer.stage,
        "facts": facts,
        "unknowns": unknowns,
        "next_actions": next_actions,
        "last_interaction_at": last_interaction_at,
        "analysis_mode": "deterministic_evidence_rules",
        "conversion_probability": None,
        "limitations": [
            "仅基于当前 CRM 字段、沟通记录和已同步企业微信资料生成。",
            "企业名称、职位或微信展示名不代表购买意向或支付能力。",
            "没有足够样本和经过验证的模型，不输出成交概率。",
            "建议动作须由销售结合真实沟通判断，不自动发送消息或承诺价格、库存、交付时间。",
        ],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
