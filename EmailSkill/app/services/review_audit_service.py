from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from app.adapters.excel.workbook import apply_patches, read_excel_context
from app.domain.models.excel_review import ReviewSuggestion
from app.services.excel_review_service import rollback_review_output


def load_review_audit(audit_log_file: Path) -> dict[str, Any]:
    try:
        payload = json.loads(audit_log_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"audit_log_file 解析失败: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("audit_log_file 内容不是对象")
    return payload


def _is_within_base(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def _validate_payload_path(*, label: str, path: Path, allowed_root: Path | None) -> None:
    if allowed_root is None:
        return
    if not _is_within_base(path, allowed_root):
        raise ValueError(f"{label} 超出允许目录: {allowed_root}")


def _normalize_suggestion_ids(values: list[str] | None) -> list[str]:
    seen: set[str] = set()
    normalized: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        normalized.append(text)
    return normalized


def _suggestion_from_dict(payload: dict[str, Any]) -> ReviewSuggestion:
    return ReviewSuggestion(
        suggestion_id=str(payload.get("suggestion_id", "")).strip(),
        row_number=int(payload.get("row_number")),
        column_name=str(payload.get("column_name", "")).strip(),
        suggested_value=payload.get("suggested_value"),
        current_value=payload.get("current_value"),
        reason=str(payload.get("reason", "")).strip(),
        confidence=float(payload.get("confidence", 0.0) or 0.0),
        action=str(payload.get("action", "manual_review")).strip() or "manual_review",
        source_rule_ids=[str(item).strip() for item in payload.get("source_rule_ids", []) if str(item).strip()],
        review_block_id=str(payload.get("review_block_id", "")).strip(),
        source=str(payload.get("source", "rule_engine")).strip() or "rule_engine",
    )


def apply_review_decision(
    *,
    audit_log_file: Path,
    approved_suggestion_ids: list[str] | None = None,
    blocked_suggestion_ids: list[str] | None = None,
    allowed_root: Path | None = None,
) -> dict[str, Any]:
    payload = load_review_audit(audit_log_file)
    suggestion_items = payload.get("all_suggestions") or []
    if not isinstance(suggestion_items, list):
        raise ValueError("audit_log_file 缺少 all_suggestions 列表")

    suggestions = [_suggestion_from_dict(item) for item in suggestion_items if isinstance(item, dict)]
    suggestion_map = {item.suggestion_id: item for item in suggestions if item.suggestion_id}

    approved_ids = _normalize_suggestion_ids(approved_suggestion_ids)
    blocked_ids = _normalize_suggestion_ids(blocked_suggestion_ids)
    unknown_ids = sorted(
        suggestion_id
        for suggestion_id in approved_ids + blocked_ids
        if suggestion_id not in suggestion_map
    )
    if unknown_ids:
        raise ValueError(f"未知 suggestion_id: {', '.join(unknown_ids)}")

    approved_ids = [item for item in approved_ids if item not in set(blocked_ids)]
    selected_suggestions = [suggestion_map[item] for item in approved_ids]

    backup_file = Path(str(payload.get("backup_file") or "")).expanduser().resolve()
    output_file = Path(str(payload.get("output_file") or "")).expanduser().resolve()
    _validate_payload_path(label="backup_file", path=backup_file, allowed_root=allowed_root)
    _validate_payload_path(label="output_file", path=output_file, allowed_root=allowed_root)
    if not backup_file.exists():
        raise ValueError(f"backup_file 不存在: {backup_file}")
    if not output_file.parent.exists():
        output_file.parent.mkdir(parents=True, exist_ok=True)

    _, headers, _, _, _ = read_excel_context(backup_file)
    allowed_fields = set(payload.get("effective_settings", {}).get("allowed_fields") or headers.keys())
    applied_changes, rejected_changes = apply_patches(
        excel_in=backup_file,
        excel_out=output_file,
        patches=[item.to_field_patch() for item in selected_suggestions],
        allowed_fields=allowed_fields,
    )

    approved_set = set(approved_ids)
    blocked_set = set(blocked_ids)
    remaining_manual_review = [
        item
        for item in suggestion_items
        if isinstance(item, dict)
        and str(item.get("suggestion_id", "")).strip()
        and str(item.get("suggestion_id", "")).strip() not in approved_set
        and str(item.get("suggestion_id", "")).strip() not in blocked_set
    ]
    blocked_suggestions = [
        item
        for item in suggestion_items
        if isinstance(item, dict) and str(item.get("suggestion_id", "")).strip() in blocked_set
    ]

    payload["status"] = "success" if not remaining_manual_review else "manual_review"
    payload["applied_changes"] = applied_changes
    payload["rejected_changes"] = rejected_changes
    payload["manual_review_suggestions"] = remaining_manual_review
    payload["blocked_review_suggestions"] = blocked_suggestions
    payload["program_global_review"] = {
        **(payload.get("program_global_review") or {}),
        "approved_suggestion_ids": approved_ids,
        "blocked_suggestion_ids": blocked_ids,
        "source": "manual_decision",
    }
    payload["manual_decision"] = {
        "approved_suggestion_ids": approved_ids,
        "blocked_suggestion_ids": blocked_ids,
        "applied_change_count": len(applied_changes),
        "rejected_change_count": len(rejected_changes),
        "remaining_manual_review_count": len(remaining_manual_review),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    audit_log_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "status": payload["status"],
        "audit_log_file": str(audit_log_file),
        "output_file": str(output_file),
        "approved_suggestion_ids": approved_ids,
        "blocked_suggestion_ids": blocked_ids,
        "applied_change_count": len(applied_changes),
        "rejected_change_count": len(rejected_changes),
        "remaining_manual_review_count": len(remaining_manual_review),
    }


def rollback_review_audit(
    *,
    audit_log_file: Path,
    allowed_root: Path | None = None,
) -> dict[str, Any]:
    payload = load_review_audit(audit_log_file)
    backup_file = Path(str(payload.get("backup_file") or "")).expanduser().resolve()
    output_file = Path(str(payload.get("output_file") or "")).expanduser().resolve()
    _validate_payload_path(label="backup_file", path=backup_file, allowed_root=allowed_root)
    _validate_payload_path(label="output_file", path=output_file, allowed_root=allowed_root)
    if not backup_file.exists():
        raise ValueError(f"backup_file 不存在: {backup_file}")

    rollback_review_output(backup_file=backup_file, target_file=output_file)

    all_suggestions = [item for item in (payload.get("all_suggestions") or []) if isinstance(item, dict)]
    payload["status"] = "manual_review" if all_suggestions else "success"
    payload["applied_changes"] = []
    payload["rejected_changes"] = []
    payload["manual_review_suggestions"] = all_suggestions
    payload["blocked_review_suggestions"] = []
    payload["program_global_review"] = {
        **(payload.get("program_global_review") or {}),
        "approved_suggestion_ids": [],
        "blocked_suggestion_ids": [],
        "source": "manual_rollback",
    }
    payload["manual_decision"] = {
        "approved_suggestion_ids": [],
        "blocked_suggestion_ids": [],
        "applied_change_count": 0,
        "rejected_change_count": 0,
        "remaining_manual_review_count": len(all_suggestions),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "rollback": True,
    }
    audit_log_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "status": payload["status"],
        "audit_log_file": str(audit_log_file),
        "output_file": str(output_file),
        "remaining_manual_review_count": len(all_suggestions),
        "rolled_back": True,
    }
