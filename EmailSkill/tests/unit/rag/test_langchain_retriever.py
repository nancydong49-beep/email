from __future__ import annotations

import builtins
from pathlib import Path

import pytest

from app.adapters.rag.langchain_retriever import build_langchain_retriever
from app.adapters.rag.local_retriever import load_local_rag_knowledge


def test_build_langchain_retriever_requires_optional_dependency(tmp_path: Path, monkeypatch) -> None:
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("# 规则\n1. 当 3'修饰 存在小写时，需要转为大写。\n", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")
    chunks, _, preferences = load_local_rag_knowledge(rag_dir)

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("langchain_core"):
            raise ImportError("missing langchain")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(RuntimeError, match="LangChain"):
        build_langchain_retriever(
            chunks=chunks,
            headers={"3'修饰": 1},
            row_context={15: {"3'修饰": "3'bhq1"}},
            document_context={},
            customer_preferences=preferences,
        )
