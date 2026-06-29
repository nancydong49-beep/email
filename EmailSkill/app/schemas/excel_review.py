from __future__ import annotations

from pydantic import BaseModel, Field


class ExcelReviewRequest(BaseModel):
    excel_path: str = Field(..., description="待送审 Excel 绝对路径")
    output_dir: str | None = None
    rag_corpus_dir: str | None = None
    review_rulebook_path: str | None = None
    auto_apply: bool = True


class ReviewDecisionRequest(BaseModel):
    audit_log_file: str = Field(..., description="review_audit.json 绝对路径")
    approved_suggestion_ids: list[str] = Field(default_factory=list)
    blocked_suggestion_ids: list[str] = Field(default_factory=list)


class ReviewRollbackRequest(BaseModel):
    audit_log_file: str = Field(..., description="review_audit.json 绝对路径")
