from __future__ import annotations

import re
from typing import Any


SIGNALS: dict[str, tuple[tuple[str, ...], str, str]] = {
    "price": (("价格", "多少钱", "报价", "优惠", "落地价", "预算"), "客户明确提及价格或预算", "先确认客户关注的是指导价、选装、金融方案还是最终落地费用。"),
    "product": (("配置", "续航", "空间", "座椅", "智驾", "智能驾驶", "性能", "尺寸"), "客户明确询问产品配置或性能", "确认具体车型、版本和使用场景，再用官方资料核对答复。"),
    "test_drive": (("试驾", "体验", "到店", "预约"), "客户明确提及试驾或到店体验", "确认方便的日期、时间、地点和同行人员。"),
    "delivery": (("交付", "提车", "现车", "等多久", "交车"), "客户明确询问交付或车辆可用情况", "先核实门店实时库存和官方交付信息，不作未经确认的承诺。"),
    "comparison": (("对比", "竞品", "奔驰", "宝马", "保时捷", "迈巴赫", "问界"), "客户明确表达比较或竞品关注", "询问最看重的比较维度，避免贬低竞品。"),
    "decision": (("家人", "老婆", "先生", "一起商量", "考虑一下", "再看看"), "客户提及共同决策或仍在考虑", "确认还有哪些决策人，以及需要补充什么信息。"),
}

OBJECTIONS: dict[str, tuple[str, ...]] = {
    "价格顾虑": ("太贵", "价格高", "价格有点贵", "有点贵", "超预算", "优惠少", "不值这个价"),
    "产品顾虑": ("不喜欢", "不满意", "担心质量", "担心安全", "配置不够"),
    "品牌顾虑": ("品牌不熟", "品牌认知", "保值率", "售后网点"),
    "交付顾虑": ("等太久", "交付慢", "没有现车", "什么时候能提车"),
    "决策顾虑": ("再考虑", "再看看", "和家人商量", "还没决定"),
}


def analyze_conversation(
    customer_id: str, channel: str, text: str, *, stage: str = "new", preferred_model: str | None = None
) -> dict[str, Any]:
    normalized = re.sub(r"\s+", " ", text).strip()
    # Sanitize the complete input before matching or slicing evidence excerpts.
    normalized = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[手机号已脱敏]", normalized)
    normalized = re.sub(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[邮箱已脱敏]", normalized)
    normalized = re.sub(r"(?<!\d)\d{17}[0-9Xx](?!\d)", "[证件号已脱敏]", normalized)
    evidence: list[dict[str, str]] = []
    objections: list[str] = []
    unknowns: list[str] = []
    questions: list[str] = []

    for category, (terms, interpretation, question) in SIGNALS.items():
        matched = next((term for term in terms if term in normalized), None)
        if matched:
            start = normalized.find(matched)
            excerpt = normalized[max(0, start - 24): min(len(normalized), start + len(matched) + 36)]
            evidence.append({
                "category": category,
                "evidence": excerpt,
                "interpretation": interpretation,
                "confidence": "explicit",
            })
            questions.append(question)

    for label, terms in OBJECTIONS.items():
        if any(term in normalized for term in terms):
            objections.append(label)

    if not evidence:
        unknowns.append("未识别到明确车型、价格、试驾、交付或决策信号；需销售进一步确认。")
    if "price" not in {item["category"] for item in evidence}:
        unknowns.append("预算和价格关注点尚未从本段沟通中明确。")
    if "test_drive" not in {item["category"] for item in evidence}:
        unknowns.append("是否愿意试驾尚未明确。")
    if "decision" not in {item["category"] for item in evidence}:
        unknowns.append("决策人及决策流程尚未明确。")


    stage_actions = {
        "new": ("完成首次需求探索，确认客户关注的尊界车型、用车场景和购车时间。", "感谢您关注尊界。想先了解一下，您主要考虑哪类用车场景？我可以按您的实际需求整理相关车型信息。"),
        "contacted": ("补齐车型、预算和购车时间等关键信息。", "结合刚才沟通的内容，我想再确认一下您重点关注的车型、预算范围和计划购车时间，方便我把信息整理得更准确。"),
        "qualified": ("核实核心需求与决策条件，推动安排试驾。", "根据目前沟通，下一步可以围绕您的核心用车需求进一步核对车型信息。如果您方便，我们也可以先沟通试驾安排。"),
        "test_drive": ("回访试驾体验，记录满意点、异议和下一步决策时间。", "想跟您回访一下此前的试驾体验：哪些地方符合预期，还有哪些细节希望进一步了解？我根据您的反馈逐项核实。"),
        "quoted": ("确认客户对报价构成的理解，收集具体疑问并核实有效报价。", "想确认一下此前提供的信息是否清楚，您对价格构成、车型配置或其他部分还有哪些具体疑问？我核实后再给您准确答复。"),
        "negotiating": ("识别尚未解决的决策障碍、共同决策人及下一次沟通节点。", "为了更有效地协助您做决定，想了解目前还有哪些关键问题需要解决，是否需要我补充资料或与其他决策人一起沟通？"),
        "won": ("按门店交付与售后流程做好客户服务衔接。", "感谢您的信任。后续我会按门店已确认的流程协助您跟进相关事项。"),
        "lost": ("尊重客户当前决定，按规范记录原因；未经许可不进行持续营销触达。", "感谢您此前的沟通与反馈。尊重您的决定，如后续有需要，欢迎随时联系我。"),
    }
    recommended_next_step, stage_reply = stage_actions.get(stage, stage_actions["new"])

    if objections:
        reply = "理解您目前对" + "、".join(objections) + "的顾虑。为了避免给您不准确的信息，我先把您最关注的点确认清楚，再结合官方产品资料和门店实际情况逐项说明。您目前最希望先解决哪一个问题？"
    elif evidence:
        reply = "收到，您提到的重点我已经梳理出来了。为了给您准确、贴合实际使用场景的建议，我想再确认一下：您最看重其中哪一项？我核实对应车型和官方信息后，再给您具体答复。"
    else:
        reply = "感谢您沟通。为了更准确地了解您的需求，方便说一下您这次重点关注车型、用车场景，还是购车时间安排吗？我再按您的关注点整理信息。"

    if not objections:
        reply = stage_reply
    if preferred_model:
        reply = reply.replace("尊界。", f"尊界{preferred_model}。")

    return {
        "customer_id": customer_id,
        "customer_stage": stage,
        "recommended_next_step": recommended_next_step,
        "channel": channel,
        "evidence": evidence,
        "objections": objections,
        "unknowns": unknowns,
        "recommended_questions": list(dict.fromkeys(questions))[:5],
        "reply_draft": reply,
        "follow_up_suggestion": "由销售人工确认客户原意及事实后，再决定是否发送回复；沟通确认后可手动记录互动并创建跟进任务。",
        "analysis_mode": "deterministic_keyword_rules",
        "persisted": False,
        "limitations": [
            "本接口使用关键词规则，不是大语言模型语义理解；未命中不代表客户没有该需求。",
            "仅把原文中明确出现的词句标记为证据，不推断客户身份、支付能力或成交意愿。",
            "回复草稿不包含未经核实的价格、配置、库存、金融政策或交付承诺。",
            "本次分析不保存原始沟通文本、不创建互动记录、不自动发送微信消息。",
            "阶段化动作来自固定规则；意向车型仅取自 CRM 已记录字段，不代表已核实具体版本或配置。",
        ],
    }
