from __future__ import annotations

import json
from pathlib import Path


def resolve_review_audit_path(*, fixed_excel: Path) -> Path:
    return fixed_excel.with_name(f"{fixed_excel.stem}_review_audit.json")


def build_customer_review_summary_lines(*, fixed_excel: Path) -> list[str]:
    audit_path = resolve_review_audit_path(fixed_excel=fixed_excel)
    if not audit_path.exists():
        return []
    try:
        payload = json.loads(audit_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []

    lines: list[str] = []
    for item in (payload.get("applied_changes") or [])[:8]:
        if not isinstance(item, dict):
            continue
        row_number = item.get("row_number")
        column_name = str(item.get("column_name", "")).strip()
        old_value = "" if item.get("old_value") is None else str(item.get("old_value")).strip()
        new_value = "" if item.get("new_value") is None else str(item.get("new_value")).strip()
        if row_number and column_name:
            lines.append(f"第{row_number}行 {column_name}：{old_value or '空'} -> {new_value or '空'}")
    return lines
