from __future__ import annotations

from pathlib import Path

from app.core.settings import ExcelAutofixSettings
from app.domain.models.autofix import StructuredError
from app.services.excel_review_service import run_excel_review_pipeline


def run_excel_autofix_pipeline(
    *,
    excel_path: Path,
    output_dir: Path | None = None,
    rag_corpus_dir: Path | None = None,
    review_rulebook_path: Path | None = None,
    allowed_fields: list[str] | None = None,
    structured_errors: list[StructuredError] | None = None,
    max_retries: int | None = None,
    min_llm_confidence: float | None = None,
    rag_top_k: int | None = None,
    auto_apply: bool = True,
    settings: ExcelAutofixSettings | None = None,
) -> dict[str, object]:
    return run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_corpus_dir,
        review_rulebook_path=review_rulebook_path,
        structured_errors=structured_errors,
        auto_apply=auto_apply,
        allowed_fields=allowed_fields,
        max_retries=max_retries,
        min_llm_confidence=min_llm_confidence,
        rag_top_k=rag_top_k,
        settings=settings,
    )
