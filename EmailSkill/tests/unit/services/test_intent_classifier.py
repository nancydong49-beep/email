from app.services.intent_classifier import (
    classify_new_order_intent,
    extract_json_object,
    has_customer_confirmation_intent,
    has_negative_or_delay_intent,
    llm_intent_decision,
    rule_intent_decision,
)


def test_has_customer_confirmation_intent_hits_positive_keywords() -> None:
    from app.services import intent_classifier

    original = intent_classifier.llm_intent_decision
    intent_classifier.llm_intent_decision = lambda subject, body_text, logger=None: {
        "label": "direct_order",
        "confidence": 0.93,
        "reason": "LLM判断为确认下单",
        "action": "reply_direct_synthesis_and_set_ordered",
        "source": "llm",
    }
    try:
        assert has_customer_confirmation_intent("确认一下", "请安排合成")
    finally:
        intent_classifier.llm_intent_decision = original


def test_has_customer_confirmation_intent_rejects_negative_keywords() -> None:
    from app.services import intent_classifier

    original = intent_classifier.llm_intent_decision
    intent_classifier.llm_intent_decision = lambda subject, body_text, logger=None: {
        "label": "negative_or_cancel",
        "confidence": 0.97,
        "reason": "LLM判断为暂不下单",
        "action": "no_auto_reply_manual_followup",
        "source": "llm",
    }
    try:
        assert not has_customer_confirmation_intent("确认一下", "暂不下单，后续再说")
    finally:
        intent_classifier.llm_intent_decision = original


def test_has_negative_or_delay_intent_hits_keywords() -> None:
    from app.services import intent_classifier

    original = intent_classifier.llm_intent_decision
    intent_classifier.llm_intent_decision = lambda subject, body_text, logger=None: {
        "label": "negative_or_cancel",
        "confidence": 0.96,
        "reason": "LLM判断为取消或延后",
        "action": "no_auto_reply_manual_followup",
        "source": "llm",
    }
    try:
        assert has_negative_or_delay_intent("Re", "先 hold 一下，暂不安排")
    finally:
        intent_classifier.llm_intent_decision = original


def test_extract_json_object_reads_embedded_json() -> None:
    text = 'model says: {"label":"inquiry","confidence":0.8}'
    assert extract_json_object(text) == {"label": "inquiry", "confidence": 0.8}


def test_rule_intent_decision_prefers_direct_order() -> None:
    from app.services import intent_classifier

    original = intent_classifier.llm_intent_decision
    intent_classifier.llm_intent_decision = lambda subject, body_text, logger=None: {
        "label": "direct_order",
        "confidence": 0.92,
        "reason": "LLM判断为直接下单",
        "action": "reply_direct_synthesis_and_set_ordered",
        "source": "llm",
    }
    try:
        result = rule_intent_decision("请下单", "可以安排")
        assert result is not None
        assert result["label"] == "direct_order"
        assert result["source"] == "llm"
    finally:
        intent_classifier.llm_intent_decision = original


def test_classify_new_order_intent_falls_back_to_rule() -> None:
    from app.services import intent_classifier

    original = intent_classifier.llm_intent_decision
    intent_classifier.llm_intent_decision = lambda subject, body_text, logger=None: {
        "label": "inquiry",
        "confidence": 0.88,
        "reason": "LLM判断为询价",
        "action": "reply_inquiry_and_set_waiting",
        "source": "llm",
    }
    try:
        result = classify_new_order_intent("价格咨询", "请问报价多少")
        assert result["label"] == "inquiry"
        assert result["source"] == "llm"
    finally:
        intent_classifier.llm_intent_decision = original


def test_llm_intent_decision_uses_gateway(monkeypatch) -> None:
    monkeypatch.setenv("INTENT_LLM_API_KEY", "token")
    captured: dict = {}

    def fake_call_chat_json(**kwargs):
        captured.update(kwargs)
        return {
            "label": "direct_order",
            "confidence": 0.91,
            "reason": "LLM判断为直接下单",
            "action": "reply_direct_synthesis_and_set_ordered",
        }

    monkeypatch.setattr(
        "app.services.intent_classifier.call_chat_json",
        fake_call_chat_json,
    )

    result = llm_intent_decision("Re: 报价", "请直接安排下单")

    assert result is not None
    assert result["label"] == "direct_order"
    assert result["source"] == "llm"
    assert "Body:\n请直接安排下单" in captured["user_content"]
    assert "Subject:" not in captured["user_content"]


def test_llm_intent_decision_defaults_to_local_vllm(monkeypatch) -> None:
    monkeypatch.delenv("INTENT_LLM_API_KEY", raising=False)
    monkeypatch.delenv("INTENT_LLM_API_URL", raising=False)
    monkeypatch.delenv("INTENT_LLM_MODEL", raising=False)
    captured: dict = {}

    def fake_call_chat_json(**kwargs):
        captured.update(kwargs)
        return {
            "label": "inquiry",
            "confidence": 0.88,
            "reason": "LLM判断为询价",
            "action": "reply_inquiry_and_set_waiting",
        }

    monkeypatch.setattr("app.services.intent_classifier.call_chat_json", fake_call_chat_json)

    result = llm_intent_decision("报价咨询", "请问这个多久能交付")

    assert result is not None
    assert captured["api_key"] == "EMPTY"
    assert captured["api_url"] == "http://127.0.0.1:8000/v1/chat/completions"
    assert captured["model"] == "Qwen3.5-35B-A3B"
