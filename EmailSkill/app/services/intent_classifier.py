from __future__ import annotations

import json
import os
from typing import Callable, Optional

from app.adapters.llm.chat_gateway import call_chat_json, extract_json_object
from app.core.settings import LLMSettings, default_local_llm_api_key


Logger = Callable[[str], None]


def has_customer_confirmation_intent(subject: str, body_text: str) -> bool:
    decision = llm_intent_decision(subject, body_text)
    if not decision:
        return False
    return str(decision.get("label", "")).strip() == "direct_order"


def has_negative_or_delay_intent(subject: str, body_text: str) -> bool:
    decision = llm_intent_decision(subject, body_text)
    if not decision:
        return False
    return str(decision.get("label", "")).strip() == "negative_or_cancel"


def rule_intent_decision(subject: str, body_text: str) -> Optional[dict]:
    return llm_intent_decision(subject, body_text)

def llm_intent_decision(subject: str, body_text: str, logger: Logger | None = None) -> Optional[dict]:
    api_key = (
        os.getenv("INTENT_LLM_API_KEY", "").strip()
        or default_local_llm_api_key(disabled_env_vars=("INTENT_LLM_DISABLED",))
    )
    if not api_key:
        return None
    default_settings = LLMSettings()
    api_url = os.getenv("INTENT_LLM_API_URL", default_settings.api_url).strip()
    model = os.getenv("INTENT_LLM_MODEL", default_settings.model).strip()
    backend = os.getenv("INTENT_LLM_BACKEND", default_settings.backend).strip().lower()
    timeout = int(os.getenv("INTENT_LLM_TIMEOUT_SECONDS", "60").strip() or "60")

    system_prompt = (
        "你是订单邮件意图分类器。"
        "请将客户意图分类为 direct_order / inquiry / negative_or_cancel / unclear。"
        "禁止输出思考过程、Thinking Process、<think> 标签、示例或代码块。"
        "仅输出JSON对象，不要输出其他内容。"
    )
    user_content = (
        "请仅根据以下邮件正文判断客户当前意图。\n"
        f"Body:\n{body_text}\n\n"
        "返回JSON字段：\n"
        "{"
        "\"label\":\"direct_order|inquiry|negative_or_cancel|unclear\","
        "\"confidence\":0-1,"
        "\"reason\":\"简短原因\","
        "\"action\":\"reply_direct_synthesis_and_set_ordered|reply_inquiry_and_set_waiting|no_auto_reply_manual_followup|reply_inquiry_default\""
        "}"
    )
    try:
        parsed = call_chat_json(
            api_key=api_key,
            api_url=api_url,
            model=model,
            system_prompt=system_prompt,
            user_content=user_content,
            timeout=timeout,
            backend=backend,
            logger=logger,
        )
        if not parsed:
            return None
        label = str(parsed.get("label", "")).strip()
        if label not in ("direct_order", "inquiry", "negative_or_cancel", "unclear"):
            return None
        return {
            "label": label,
            "confidence": float(parsed.get("confidence", 0.5)),
            "reason": str(parsed.get("reason", "")).strip() or "LLM语义判断",
            "action": str(parsed.get("action", "")).strip() or "reply_inquiry_default",
            "source": "llm",
        }
    except Exception as exc:
        if logger is not None:
            logger(f"意图LLM调用失败: {exc}")
        return None


def classify_new_order_intent(subject: str, body_text: str, logger: Logger | None = None) -> dict:
    llm = llm_intent_decision(subject, body_text, logger=logger)
    if llm:
        return llm
    return {
        "label": "unclear",
        "confidence": 0.30,
        "reason": "LLM未给出明确结果",
        "action": "reply_inquiry_default",
        "source": "fallback",
    }
