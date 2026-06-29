from __future__ import annotations

from app.adapters.llm import chat_gateway


def test_derive_langchain_base_url_strips_chat_completions() -> None:
    assert chat_gateway.derive_langchain_base_url("http://127.0.0.1:8000/v1/chat/completions") == "http://127.0.0.1:8000/v1"


def test_call_chat_json_auto_uses_native_directly(monkeypatch) -> None:
    called = {"langchain": False, "native": False}

    def fake_langchain(**kwargs):
        called["langchain"] = True
        raise AssertionError("auto should not call langchain")

    def fake_native(**kwargs):
        called["native"] = True
        return '{"ok": true, "backend": "native"}'

    monkeypatch.setattr(chat_gateway, "_call_via_langchain", fake_langchain)
    monkeypatch.setattr(chat_gateway, "_call_via_native", fake_native)

    result = chat_gateway.call_chat_json(
        api_key="token",
        api_url="http://127.0.0.1:8000/v1/chat/completions",
        model="Qwen3.5-35B-A3B",
        system_prompt="system",
        user_content="user",
        backend="auto",
    )

    assert result == {"ok": True, "backend": "native"}
    assert called == {"langchain": False, "native": True}


def test_call_chat_json_langchain_returns_none_when_backend_forced(monkeypatch) -> None:
    monkeypatch.setattr(chat_gateway, "_call_via_langchain", lambda **kwargs: (_ for _ in ()).throw(RuntimeError("boom")))

    result = chat_gateway.call_chat_json(
        api_key="token",
        api_url="http://127.0.0.1:8000/v1/chat/completions",
        model="Qwen3.5-35B-A3B",
        system_prompt="system",
        user_content="user",
        backend="langchain",
    )

    assert result is None


def test_extract_json_object_prefers_last_valid_object() -> None:
    text = """
Thinking Process:
{"example": true}
<think>analysis</think>
{"label":"direct_order","confidence":0.95}
""".strip()

    assert chat_gateway.extract_json_object(text) == {
        "label": "direct_order",
        "confidence": 0.95,
    }
