from __future__ import annotations

import re
from collections import defaultdict
from copy import deepcopy
from typing import Any

from app.adapters.excel.workbook import canonical_column
from app.domain.models.excel_review import ReviewBlock, ReviewFinding, ReviewSuggestion


def _next_finding_id(prefix: str, index: int) -> str:
    return f"{prefix}-{index:04d}"


def _apply_normalize_ops(value: Any, normalize_ops: dict[str, Any]) -> Any:
    current = value
    if current in (None, "", []):
        return current
    if not isinstance(current, str):
        current = str(current)
    if normalize_ops.get("strip", False):
        current = current.strip()
    for item in normalize_ops.get("replace", []) or []:
        if not isinstance(item, dict):
            continue
        old = str(item.get("from", ""))
        new = str(item.get("to", ""))
        if old:
            current = current.replace(old, new)
    if normalize_ops.get("uppercase", False):
        current = current.upper()
    if normalize_ops.get("lowercase", False):
        current = current.lower()
    return current


def run_column_standardization(
    *,
    row_context: dict[int, dict[str, Any]],
    rulebook: dict[str, Any],
) -> tuple[dict[int, dict[str, Any]], list[ReviewFinding], list[ReviewSuggestion]]:
    normalized_rows = deepcopy(row_context)
    findings: list[ReviewFinding] = []
    suggestions: list[ReviewSuggestion] = []
    finding_index = 1
    suggestion_index = 1

    for rule in rulebook.get("column_rules", []) or []:
        if not isinstance(rule, dict):
            continue
        rule_id = str(rule.get("id", "column-rule")).strip() or "column-rule"
        column_name = canonical_column(str(rule.get("column", "")).strip())
        if not column_name:
            continue
        normalize_ops = rule.get("normalize", {}) if isinstance(rule.get("normalize"), dict) else {}
        allowed_values = {str(item) for item in (rule.get("allowed_values", []) or [])}
        regex_pattern = str(rule.get("regex", "")).strip()
        severity = str(rule.get("severity", "warning")).strip() or "warning"
        action_cfg = rule.get("action", {}) if isinstance(rule.get("action"), dict) else {}
        action = str(action_cfg.get("on_change", action_cfg.get("mode", "auto_fix"))).strip() or "auto_fix"
        confidence = float(action_cfg.get("confidence", 0.99))
        required = bool(rule.get("required", False))
        when_cfg = rule.get("when", {}) if isinstance(rule.get("when"), dict) else {}
        require_not_empty = bool(when_cfg.get("not_empty", False))

        compiled_regex = re.compile(regex_pattern) if regex_pattern else None
        for row_number, row_data in normalized_rows.items():
            current_value = row_data.get(column_name)
            text_value = "" if current_value is None else str(current_value).strip()
            if require_not_empty and not text_value:
                continue
            if required and not text_value:
                findings.append(
                    ReviewFinding(
                        finding_id=_next_finding_id("finding", finding_index),
                        rule_id=rule_id,
                        level="column",
                        severity=severity,
                        message=f"{column_name} 为空",
                        row_numbers=[row_number],
                        columns=[column_name],
                        details={"current_value": current_value},
                    )
                )
                finding_index += 1
                continue

            normalized_value = _apply_normalize_ops(current_value, normalize_ops)
            if normalized_value != current_value and normalized_value not in (None, "", []):
                suggestions.append(
                    ReviewSuggestion(
                        suggestion_id=_next_finding_id("sug", suggestion_index),
                        row_number=row_number,
                        column_name=column_name,
                        current_value=current_value,
                        suggested_value=normalized_value,
                        reason=f"{column_name} 按列规则标准化",
                        confidence=confidence,
                        action=action,
                        source_rule_ids=[rule_id],
                        source="preflight_column_rule",
                    )
                )
                suggestion_index += 1
                row_data[column_name] = normalized_value
                current_value = normalized_value
                text_value = str(current_value).strip()

            if allowed_values and text_value and text_value not in allowed_values:
                findings.append(
                    ReviewFinding(
                        finding_id=_next_finding_id("finding", finding_index),
                        rule_id=rule_id,
                        level="column",
                        severity=severity,
                        message=f"{column_name} 不在允许值集合内",
                        row_numbers=[row_number],
                        columns=[column_name],
                        details={"current_value": current_value, "allowed_values": sorted(allowed_values)},
                    )
                )
                finding_index += 1

            if compiled_regex is not None and text_value and compiled_regex.fullmatch(text_value) is None:
                findings.append(
                    ReviewFinding(
                        finding_id=_next_finding_id("finding", finding_index),
                        rule_id=rule_id,
                        level="column",
                        severity=severity,
                        message=f"{column_name} 不匹配正则规则",
                        row_numbers=[row_number],
                        columns=[column_name],
                        details={"current_value": current_value, "regex": regex_pattern},
                    )
                )
                finding_index += 1

    return normalized_rows, findings, suggestions


def build_business_groups(
    *,
    row_context: dict[int, dict[str, Any]],
    document_context: dict[str, Any],
    rulebook: dict[str, Any],
) -> dict[str, list[int]]:
    grouping_cfg = (((rulebook.get("pipeline", {}) or {}).get("grouping", {}) or {} if isinstance(rulebook, dict) else {}))
    key_columns = [canonical_column(str(item).strip()) for item in grouping_cfg.get("key_columns", []) if str(item).strip()]
    groups: dict[str, list[int]] = defaultdict(list)

    for row_number, row_data in sorted(row_context.items()):
        key_parts: list[str] = []
        for column_name in key_columns:
            value = row_data.get(column_name, document_context.get(column_name))
            text = str(value or "").strip()
            if text:
                key_parts.append(f"{column_name}={text}")
        group_key = " | ".join(key_parts) if key_parts else "ungrouped"
        groups[group_key].append(row_number)
    return dict(groups)


def build_review_blocks(
    *,
    row_context: dict[int, dict[str, Any]],
    groups: dict[str, list[int]],
    rulebook: dict[str, Any],
) -> tuple[list[ReviewBlock], dict[int, str]]:
    grouping_cfg = (((rulebook.get("pipeline", {}) or {}).get("grouping", {}) or {} if isinstance(rulebook, dict) else {}))
    small_group_max_rows = int(grouping_cfg.get("small_group_max_rows", 5))
    large_group_cfg = grouping_cfg.get("large_group", {}) if isinstance(grouping_cfg.get("large_group"), dict) else {}
    window_size = int(large_group_cfg.get("window_size", 5))
    overlap = int(large_group_cfg.get("overlap", 2))
    step = max(1, window_size - overlap)

    blocks: list[ReviewBlock] = []
    grouping_keys: dict[int, str] = {}
    for group_key, row_numbers in groups.items():
        ordered_rows = sorted(row_numbers)
        for row_number in ordered_rows:
            grouping_keys[row_number] = group_key

        if len(ordered_rows) <= small_group_max_rows:
            blocks.append(
                ReviewBlock(
                    block_id=f"block-{len(blocks) + 1:04d}",
                    group_key=group_key,
                    scope_type="small_group",
                    row_numbers=ordered_rows,
                    window_index=1,
                )
            )
            continue

        window_index = 1
        for start in range(0, len(ordered_rows), step):
            window_rows = ordered_rows[start : start + window_size]
            if not window_rows:
                continue
            blocks.append(
                ReviewBlock(
                    block_id=f"block-{len(blocks) + 1:04d}",
                    group_key=group_key,
                    scope_type="window",
                    row_numbers=window_rows,
                    window_index=window_index,
                )
            )
            window_index += 1
            if start + window_size >= len(ordered_rows):
                break
    return blocks, grouping_keys

