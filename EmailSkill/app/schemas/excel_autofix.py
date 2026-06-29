from __future__ import annotations

from pydantic import BaseModel, Field


class ExcelAutofixRequest(BaseModel):
    excel_path: str = Field(..., description="待修复 Excel 绝对路径")
    output_dir: str | None = None
    rag_corpus_dir: str | None = None
    review_rulebook_path: str | None = None
    auto_apply: bool = True
    allowed_fields: list[str] | None = None
    max_retries: int | None = None
    min_llm_confidence: float | None = None
    rag_top_k: int | None = None
