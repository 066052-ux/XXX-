from app.intelligence.conversation_analysis import analyze_conversation


def test_conversation_analysis_uses_customer_stage_for_follow_up_draft():
    result = analyze_conversation(
        customer_id="customer-1",
        channel="wechat",
        text="上周试驾后感觉不错，想再了解一下配置。",
        stage="test_drive",
        preferred_model="S800",
    )

    assert result["customer_stage"] == "test_drive"
    assert "试驾体验" in result["recommended_next_step"]
    assert "试驾体验" in result["reply_draft"]
    assert "S800" in result["reply_draft"]
    assert result["persisted"] is False


def test_objection_reply_keeps_objection_context_without_unverified_promises():
    result = analyze_conversation(
        customer_id="customer-2",
        channel="wechat",
        text="价格有点贵，超预算了。",
        stage="quoted",
    )

    assert "价格顾虑" in result["objections"]
    assert "价格顾虑" in result["reply_draft"]
    assert "优惠" not in result["reply_draft"]
    assert any("不包含未经核实的价格" in item for item in result["limitations"])


def test_conversation_analysis_redacts_personal_data_from_evidence():
    result = analyze_conversation(
        customer_id="customer-3",
        channel="wechat",
        text="可以联系我 13812345678，邮箱 test@example.com，我想预约试驾。",
        stage="qualified",
    )

    evidence_text = " ".join(item["evidence"] for item in result["evidence"])
    assert "13812345678" not in evidence_text
    assert "test@example.com" not in evidence_text
    assert "[手机号已脱敏]" in evidence_text or "[邮箱已脱敏]" in evidence_text
