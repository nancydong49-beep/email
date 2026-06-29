from __future__ import annotations

from app.adapters.llm.qwen_client import call_fix_decision
from app.core.settings import LLMSettings
from app.domain.models.autofix import StructuredError


def test_call_fix_decision_uses_langchain_chain_when_enabled(monkeypatch) -> None:
    monkeypatch.setenv("MES_FIX_LLM_API_KEY", "token")
    monkeypatch.setattr(
        "app.adapters.llm.qwen_client.invoke_autofix_chain",
        lambda **kwargs: {
            "can_auto_fix": True,
            "confidence": 0.95,
            "reason": "LangChain chain",
            "patches": [
                {
                    "row_number": 15,
                    "column_name": "3'修饰",
                    "new_value": "3'BHQ1",
                    "reason": "转大写",
                    "confidence": 0.99,
                }
            ],
            "issues": [],
        },
    )

    decision = call_fix_decision(
        structured_errors=[StructuredError(row_number=15, column_name="3'修饰", error_type="modifier_case", raw_message="包含小写字母")],
        row_context={15: {"3'修饰": "3'bhq1"}},
        document_context={"客户姓名": "TEST"},
        allowed_fields=["3'修饰"],
        business_rules="规则文本",
        customer_preferences={},
        rag_hits=[],
        min_confidence=0.75,
        settings=LLMSettings(backend="langchain"),
    )

    assert decision.can_auto_fix is True
    assert decision.reason == "LangChain chain"
    assert decision.patches[0].new_value == "3'BHQ1"


def test_call_fix_decision_auto_uses_native_directly(monkeypatch) -> None:
    monkeypatch.setenv("MES_FIX_LLM_API_KEY", "token")
    monkeypatch.setattr(
        "app.adapters.llm.qwen_client.invoke_autofix_chain",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("auto should not call langchain chain")),
    )
    monkeypatch.setattr(
        "app.adapters.llm.qwen_client.call_chat_json",
        lambda **kwargs: {
            "can_auto_fix": False,
            "confidence": 0.4,
            "reason": "native fallback",
            "patches": [],
            "issues": [{"row_number": 15, "column_name": "3'修饰", "error_type": "modifier_case", "raw_message": "仍需人工处理"}],
        },
    )

    decision = call_fix_decision(
        structured_errors=[],
        row_context={15: {"3'修饰": "3'bhq1"}},
        document_context={},
        allowed_fields=["3'修饰"],
        business_rules="规则文本",
        customer_preferences={},
        rag_hits=[],
        min_confidence=0.75,
        settings=LLMSettings(backend="auto"),
    )

    assert decision.can_auto_fix is False
    assert decision.reason == "native fallback"
    assert decision.issues[0].column_name == "3'修饰"


def test_call_fix_decision_defaults_to_local_vllm(monkeypatch) -> None:
    monkeypatch.delenv("MES_FIX_LLM_API_KEY", raising=False)
    captured: dict[str, object] = {}

    def fake_call_chat_json(**kwargs):
        captured.update(kwargs)
        return {
            "can_auto_fix": True,
            "confidence": 0.91,
            "reason": "local vllm",
            "patches": [
                {
                    "row_number": 15,
                    "column_name": "3'修饰",
                    "new_value": "3'BHQ1",
                    "reason": "修正",
                    "confidence": 0.99,
                }
            ],
            "issues": [],
        }

    monkeypatch.setattr("app.adapters.llm.qwen_client.call_chat_json", fake_call_chat_json)

    decision = call_fix_decision(
        structured_errors=[],
        row_context={15: {"3'修饰": "3'bhq1"}},
        document_context={},
        allowed_fields=["3'修饰"],
        business_rules="规则文本",
        customer_preferences={},
        rag_hits=[],
        min_confidence=0.75,
    )

    assert decision.can_auto_fix is True
    assert captured["api_key"] == "EMPTY"
    assert captured["api_url"] == "http://127.0.0.1:8000/v1/chat/completions"
    assert captured["model"] == "Qwen3.5-35B-A3B"
