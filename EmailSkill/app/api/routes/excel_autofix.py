from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse

from app.api.path_guard import resolve_allowed_api_path
from app.api.security import require_api_key
from app.core.paths import DEFAULT_OUTPUT_ROOT
from app.schemas.excel_autofix import ExcelAutofixRequest
from app.schemas.excel_review import ExcelReviewRequest, ReviewDecisionRequest, ReviewRollbackRequest
from app.services.excel_autofix_service import run_excel_autofix_pipeline
from app.services.excel_review_service import run_excel_review_pipeline
from app.services.review_audit_service import apply_review_decision, rollback_review_audit


router = APIRouter(prefix="/excel", tags=["excel"], dependencies=[Depends(require_api_key)])


REVIEW_CONSOLE_TEMPLATE_PATH = Path(__file__).resolve().parents[1] / "templates" / "excel_reviews_console.html"


@lru_cache(maxsize=1)
def _load_reviews_console_template() -> str:
    return REVIEW_CONSOLE_TEMPLATE_PATH.read_text(encoding="utf-8")


def _reviews_console_html(*, output_dir: str) -> str:
    template = _load_reviews_console_template()
    return template.replace("__OUTPUT_DIR_JSON__", json.dumps(output_dir, ensure_ascii=False))


def _resolve_review_root(output_dir: str | None) -> Path:
    return resolve_allowed_api_path(output_dir, field_name="output_dir", default=DEFAULT_OUTPUT_ROOT)


def _is_within_base(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def _list_review_audits(root: Path, limit: int) -> list[dict]:
    audit_files = sorted(
        root.rglob("*_review_audit.json"),
        key=lambda item: item.stat().st_mtime if item.exists() else 0,
        reverse=True,
    )[:limit]
    items: list[dict] = []
    for audit_file in audit_files:
        try:
            payload = json.loads(audit_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        items.append(
            {
                "audit_log_file": str(audit_file),
                "customer_folder": audit_file.parent.name,
                "file_name": audit_file.name,
                "status": payload.get("status"),
                "source_file": payload.get("source_file"),
                "output_file": payload.get("output_file"),
                "manual_review_count": len(payload.get("manual_review_suggestions") or []),
                "applied_change_count": len(payload.get("applied_changes") or []),
                "updated_at": audit_file.stat().st_mtime,
            }
        )
    return items


@router.post("/autofix")
def autofix_excel(request: ExcelAutofixRequest) -> dict:
    return run_excel_autofix_pipeline(
        excel_path=resolve_allowed_api_path(request.excel_path, field_name="excel_path"),
        output_dir=resolve_allowed_api_path(request.output_dir, field_name="output_dir") if request.output_dir else None,
        rag_corpus_dir=(
            resolve_allowed_api_path(request.rag_corpus_dir, field_name="rag_corpus_dir")
            if request.rag_corpus_dir
            else None
        ),
        review_rulebook_path=(
            resolve_allowed_api_path(request.review_rulebook_path, field_name="review_rulebook_path")
            if request.review_rulebook_path
            else None
        ),
        auto_apply=request.auto_apply,
        allowed_fields=request.allowed_fields,
        max_retries=request.max_retries,
        min_llm_confidence=request.min_llm_confidence,
        rag_top_k=request.rag_top_k,
    )


@router.post("/review")
def review_excel(request: ExcelReviewRequest) -> dict:
    return run_excel_review_pipeline(
        excel_path=resolve_allowed_api_path(request.excel_path, field_name="excel_path"),
        output_dir=resolve_allowed_api_path(request.output_dir, field_name="output_dir") if request.output_dir else None,
        rag_corpus_dir=(
            resolve_allowed_api_path(request.rag_corpus_dir, field_name="rag_corpus_dir")
            if request.rag_corpus_dir
            else None
        ),
        review_rulebook_path=(
            resolve_allowed_api_path(request.review_rulebook_path, field_name="review_rulebook_path")
            if request.review_rulebook_path
            else None
        ),
        auto_apply=request.auto_apply,
    )


@router.get("/reviews")
def list_review_audits(
    output_dir: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
) -> dict:
    root = _resolve_review_root(output_dir)
    items = [] if not root.exists() else _list_review_audits(root, limit)
    return {
        "status": "ok",
        "output_root": str(root),
        "count": len(items),
        "items": items,
    }


@router.get("/reviews/detail")
def get_review_audit_detail(
    audit_log_file: str = Query(...),
    output_dir: str | None = Query(default=None),
) -> dict:
    root = _resolve_review_root(output_dir)
    audit_path = resolve_allowed_api_path(audit_log_file, field_name="audit_log_file")
    if not _is_within_base(audit_path, root):
        raise HTTPException(status_code=400, detail="audit_log_file 超出 output_dir 范围")
    if not audit_path.exists() or not audit_path.is_file():
        raise HTTPException(status_code=404, detail="audit_log_file 不存在")
    try:
        payload = json.loads(audit_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"audit_log_file 解析失败: {exc}") from exc
    return {
        "status": "ok",
        "audit_log_file": str(audit_path),
        "payload": payload,
    }


@router.post("/reviews/decision")
def post_review_decision(
    request: ReviewDecisionRequest,
    output_dir: str | None = Query(default=None),
) -> dict:
    root = _resolve_review_root(output_dir)
    audit_path = resolve_allowed_api_path(request.audit_log_file, field_name="audit_log_file")
    if not _is_within_base(audit_path, root):
        raise HTTPException(status_code=400, detail="audit_log_file 超出 output_dir 范围")
    if not audit_path.exists() or not audit_path.is_file():
        raise HTTPException(status_code=404, detail="audit_log_file 不存在")
    try:
        return apply_review_decision(
            audit_log_file=audit_path,
            approved_suggestion_ids=request.approved_suggestion_ids,
            blocked_suggestion_ids=request.blocked_suggestion_ids,
            allowed_root=root,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/reviews/rollback")
def post_review_rollback(
    request: ReviewRollbackRequest,
    output_dir: str | None = Query(default=None),
) -> dict:
    root = _resolve_review_root(output_dir)
    audit_path = resolve_allowed_api_path(request.audit_log_file, field_name="audit_log_file")
    if not _is_within_base(audit_path, root):
        raise HTTPException(status_code=400, detail="audit_log_file 超出 output_dir 范围")
    if not audit_path.exists() or not audit_path.is_file():
        raise HTTPException(status_code=404, detail="audit_log_file 不存在")
    try:
        return rollback_review_audit(audit_log_file=audit_path, allowed_root=root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/reviews/ui", response_class=HTMLResponse)
def review_console_ui(
    output_dir: str | None = Query(default=None),
) -> HTMLResponse:
    root = _resolve_review_root(output_dir)
    return HTMLResponse(_reviews_console_html(output_dir=str(root)))
