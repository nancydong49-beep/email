from __future__ import annotations

from typing import Any

from app.adapters.rag.local_retriever import build_retrieval_index, retrieve_local_rag
from app.domain.models.autofix import StructuredError


def build_langchain_retriever(
    *,
    chunks: list[dict[str, Any]],
    headers: dict[str, int],
    row_context: dict[int, dict[str, Any]],
    document_context: dict[str, Any],
    structured_errors: list[StructuredError] | None = None,
    top_k: int = 6,
    customer_preferences: dict[str, Any] | None = None,
    retrieval_index: dict[str, Any] | None = None,
):
    try:
        from langchain_core.documents import Document
        from langchain_core.retrievers import BaseRetriever
    except ImportError as exc:
        raise RuntimeError("未安装 LangChain 依赖，请使用 `pip install -e .[langchain]`") from exc

    selected_index = retrieval_index or build_retrieval_index(chunks)
    base_document_context = dict(document_context)
    base_structured_errors = list(structured_errors or [])

    class LocalRAGLangChainRetriever(BaseRetriever):
        def _get_relevant_documents(self, query: str, *, run_manager=None) -> list[Document]:
            effective_document_context = dict(base_document_context)
            if query and str(query).strip():
                effective_document_context["langchain_query"] = str(query).strip()

            hits = retrieve_local_rag(
                chunks=chunks,
                headers=headers,
                row_context=row_context,
                document_context=effective_document_context,
                structured_errors=base_structured_errors,
                top_k=top_k,
                customer_preferences=customer_preferences,
                retrieval_index=selected_index,
            )
            documents: list[Document] = []
            for hit in hits:
                metadata = {
                    "source": hit.get("source"),
                    "source_type": hit.get("source_type"),
                    "score": hit.get("score"),
                    "match_summary": hit.get("match_summary"),
                    "retrieval_stats": hit.get("retrieval_stats"),
                }
                if isinstance(hit.get("metadata"), dict):
                    metadata.update(hit["metadata"])
                documents.append(Document(page_content=str(hit.get("text", "")), metadata=metadata))
            return documents

    return LocalRAGLangChainRetriever()
