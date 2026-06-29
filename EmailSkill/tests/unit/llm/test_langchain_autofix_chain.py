from __future__ import annotations

import builtins

import pytest

from app.adapters.llm.langchain_autofix_chain import build_autofix_user_payload, invoke_autofix_chain
from app.domain.models.autofix import StructuredError


def test_build_autofix_user_payload_contains_document_and_rag_hits() -> None:
    payload = build_autofix_user_payload(
        structured_errors=[StructuredError(row_number=15, column_name="3'修饰", error_type="modifier_case", raw_message="包含小写字母")],
        row_context={15: {"3'修饰": "3'bhq1"}},
        document_context={"客户姓名": "TEST"},
        allowed_fields=["3'修饰"],
        business_rules="规则文本",
        customer_preferences={"customers": [{"customer_key": "TEST"}]},
        rag_hits=[{"text": "命中规则", "source_type": "rules"}],
        min_confidence=0.75,
    )

    assert payload["document_context"]["客户姓名"] == "TEST"
    assert payload["rag_hits"][0]["source_type"] == "rules"
    assert payload["constraints"]["min_confidence"] == 0.75


def test_invoke_autofix_chain_requires_optional_dependency(monkeypatch) -> None:
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("langchain_core") or name.startswith("langchain_openai"):
            raise ImportError("missing langchain")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(RuntimeError, match="LangChain"):
        invoke_autofix_chain(
            api_key="token",
            api_url="http://127.0.0.1:8000/v1/chat/completions",
            model="Qwen3.5-35B-A3B",
            structured_errors=[],
            row_context={},
            document_context={},
            allowed_fields=["3'修饰"],
            business_rules="规则文本",
            customer_preferences={},
            rag_hits=[],
            min_confidence=0.75,
        )
