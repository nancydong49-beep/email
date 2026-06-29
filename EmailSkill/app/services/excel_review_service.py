from __future__ import annotations

import json
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from app.adapters.excel.order_metadata import extract_customer_unit_and_name
from app.adapters.excel.review_preprocessor import build_business_groups, build_review_blocks
from app.adapters.excel.workbook import (
    apply_patches,
    canonical_column,
    copy_excel_atomic,
    is_valid_excel_file,
    read_excel_context,
)
from app.adapters.llm.chat_gateway import call_chat_json
from app.adapters.llm.excel_review_prompts import (
    GLOBAL_REVIEW_JSON_SCHEMA,
    LOCAL_REVIEW_JSON_SCHEMA,
    build_global_review_prompt_text,
    build_global_review_system_prompt,
    build_local_review_prompt_text,
    build_local_review_system_prompt,
)
from app.adapters.rag.local_retriever import build_retrieval_index, load_local_rag_knowledge, retrieve_local_rag
from app.adapters.rag.review_ingestion import build_rag_ingestion_records
from app.adapters.rag.review_rule_loader import load_review_rulebook
from app.core.settings import ExcelAutofixSettings, LLMSettings, default_local_llm_api_key
from app.domain.models.autofix import StructuredError
from app.domain.models.excel_review import GlobalReviewDecision, GlobalReviewIssue, ReviewBlock, ReviewFinding, ReviewSuggestion
from app.utils.serialization import to_jsonable


def _api_key() -> str:
    return (
        os.getenv("MES_FIX_LLM_API_KEY", "").strip()
        or default_local_llm_api_key(disabled_env_vars=("MES_FIX_LLM_DISABLED",))
    )


def rollback_review_output(*, backup_file: Path, target_file: Path) -> Path:
    target_file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(backup_file, target_file)
    return target_file


def _safe_customer_folder_name(customer_unit: str) -> str:
    text = str(customer_unit or "").strip() or "客户单位未知"
    text = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", text)
    return text[:120] or "客户单位未知"


def _resolve_review_output_dir(
    *,
    excel_path: Path,
    output_dir: Path | None,
    settings: ExcelAutofixSettings,
) -> Path:
    base_output_dir = (output_dir or settings.output_root).expanduser().resolve()
    try:
        customer_unit, _ = extract_customer_unit_and_name(excel_path)
    except Exception:
        customer_unit = "客户单位未知"
    return base_output_dir / _safe_customer_folder_name(customer_unit)


def _next_id(prefix: str, index: int) -> str:
    return f"{prefix}-{index:04d}"


def _slice_row_context(row_context: dict[int, dict[str, Any]], row_numbers: list[int]) -> dict[int, dict[str, Any]]:
    return {row_number: row_context[row_number] for row_number in row_numbers if row_number in row_context}


def _select_rulebook_excerpt(rulebook: dict[str, Any], row_context: dict[int, dict[str, Any]]) -> dict[str, Any]:
    active_columns = {canonical_column(column_name) for row in row_context.values() for column_name in row.keys()}
    return {
        "column_rules": [
            rule
            for rule in rulebook.get("column_rules", []) or []
            if canonical_column(str((rule or {}).get("column", "")).strip()) in active_columns
        ],
        "row_rules": list(rulebook.get("row_rules", []) or []),
        "cross_row_rules": list(rulebook.get("cross_row_rules", []) or []),
    }


def _is_formula_like(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.lstrip().startswith("=")
    return "Formula" in value.__class__.__name__


def _is_empty_cell(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


LLM_NON_OVERRIDE_COLUMNS = {
    "溶解浓度(uM)",
}


def _findings_to_structured_errors(findings: list[ReviewFinding]) -> list[StructuredError]:
    errors: list[StructuredError] = []
    for finding in findings:
        row_number = finding.row_numbers[0] if finding.row_numbers else None
        column_name = finding.columns[0] if finding.columns else None
        errors.append(
            StructuredError(
                row_number=row_number,
                column_name=column_name,
                error_type=finding.level,
                raw_message=finding.message,
            )
        )
    return errors


def _structured_errors_to_review_findings(
    structured_errors: list[StructuredError],
    *,
    review_block_id: str = "",
    start_index: int = 1,
) -> list[ReviewFinding]:
    findings: list[ReviewFinding] = []
    for offset, issue in enumerate(structured_errors, start=start_index):
        findings.append(
            ReviewFinding(
                finding_id=_next_id("finding", offset),
                rule_id=issue.error_type or "mes_validation",
                level="preflight",
                severity="warning",
                message=issue.raw_message or "MES 校验报错",
                row_numbers=[issue.row_number] if isinstance(issue.row_number, int) else [],
                columns=[issue.column_name] if issue.column_name else [],
                review_block_id=review_block_id,
                details={"source": "mes_validation"},
                source="mes_validation",
            )
        )
    return findings


def _filter_structured_errors_for_rows(
    structured_errors: list[StructuredError],
    row_numbers: list[int],
) -> list[StructuredError]:
    allowed_rows = set(row_numbers)
    return [
        issue
        for issue in structured_errors
        if issue.row_number is None or issue.row_number in allowed_rows
    ]


def _allowed_target_cells(structured_errors: list[StructuredError]) -> set[tuple[int, str]]:
    return {
        (issue.row_number, canonical_column(issue.column_name))
        for issue in structured_errors
        if isinstance(issue.row_number, int) and str(issue.column_name or "").strip()
    }


def _parse_local_review_payload(
    *,
    payload: dict[str, Any] | None,
    block: ReviewBlock,
    block_row_context: dict[int, dict[str, Any]],
    start_index: int,
    allowed_target_cells: set[tuple[int, str]] | None = None,
) -> tuple[list[ReviewFinding], list[ReviewSuggestion], int]:
    if not isinstance(payload, dict):
        return [], [], start_index

    findings: list[ReviewFinding] = []
    suggestions: list[ReviewSuggestion] = []
    suggestion_index = start_index
    allowed_rows = set(block_row_context.keys())

    for issue in payload.get("issues", []) or []:
        if not isinstance(issue, dict):
            continue
        findings.append(
            ReviewFinding(
                finding_id=_next_id("finding", 100000 + len(findings) + 1),
                rule_id=str(issue.get("rule_id", "llm-review")).strip() or "llm-review",
                level="local_llm",
                severity=str(issue.get("severity", "warning")).strip() or "warning",
                message=str(issue.get("message", "")).strip() or "LLM指出局部问题",
                row_numbers=[int(item) for item in (issue.get("row_numbers", []) or []) if isinstance(item, int)],
                columns=[canonical_column(str(item).strip()) for item in (issue.get("columns", []) or []) if str(item).strip()],
                review_block_id=block.block_id,
                source="llm",
            )
        )

    for item in payload.get("suggestions", []) or []:
        if not isinstance(item, dict):
            continue
        try:
            row_number = int(item.get("row_number"))
        except Exception:
            continue
        if row_number not in allowed_rows:
            continue
        column_name = canonical_column(str(item.get("column_name", "")).strip())
        if not column_name:
            continue
        if allowed_target_cells is not None and (row_number, column_name) not in allowed_target_cells:
            continue
        current_value = block_row_context.get(row_number, {}).get(column_name)
        action = str(item.get("action", "manual_review")).strip() or "manual_review"
        reason = str(item.get("reason", "")).strip() or "LLM局部送审建议"
        if (
            column_name in LLM_NON_OVERRIDE_COLUMNS
            and not _is_empty_cell(current_value)
            and to_jsonable(current_value) != to_jsonable(item.get("suggested_value"))
        ):
            action = "manual_review"
            reason = f"{reason}；该字段已有显式值，LLM 不允许直接覆盖，只能保留为人工建议。"
        suggestions.append(
            ReviewSuggestion(
                suggestion_id=_next_id("sug", suggestion_index),
                row_number=row_number,
                column_name=column_name,
                current_value=current_value,
                suggested_value=item.get("suggested_value"),
                reason=reason,
                confidence=float(item.get("confidence", 0.0)),
                action=action,
                source_rule_ids=[str(rule_id).strip() for rule_id in (item.get("source_rule_ids", []) or []) if str(rule_id).strip()],
                review_block_id=block.block_id,
                source="llm",
            )
        )
        suggestion_index += 1

    return findings, suggestions, suggestion_index


def _dedupe_suggestions(suggestions: list[ReviewSuggestion]) -> list[ReviewSuggestion]:
    by_key: dict[tuple[int, str, Any], ReviewSuggestion] = {}
    for suggestion in suggestions:
        key = (suggestion.row_number, suggestion.column_name, json.dumps(to_jsonable(suggestion.suggested_value), ensure_ascii=False, sort_keys=True))
        existing = by_key.get(key)
        if existing is None or suggestion.confidence > existing.confidence:
            by_key[key] = suggestion
    return list(by_key.values())


def _normalize_noop_value(value: Any) -> Any:
    jsonable = to_jsonable(value)
    if isinstance(jsonable, str):
        return jsonable.strip()
    return jsonable


def _is_noop_suggestion(suggestion: ReviewSuggestion) -> bool:
    return _normalize_noop_value(suggestion.current_value) == _normalize_noop_value(suggestion.suggested_value)


def _overlay_suggestions(
    row_context: dict[int, dict[str, Any]],
    suggestions: list[ReviewSuggestion],
    blocked_ids: set[str],
) -> dict[int, dict[str, Any]]:
    merged = {row_number: dict(row_data) for row_number, row_data in row_context.items()}
    for suggestion in suggestions:
        if suggestion.suggestion_id in blocked_ids:
            continue
        if suggestion.row_number not in merged:
            continue
        merged[suggestion.row_number][suggestion.column_name] = suggestion.suggested_value
    return merged


def _normalized_name(value: Any, mode: str = "strip_upper") -> str:
    text = str(value or "").strip()
    if mode == "strip_upper":
        return text.upper()
    if mode == "strip_lower":
        return text.lower()
    return text


def _build_program_global_decision(
    *,
    rulebook: dict[str, Any],
    row_context: dict[int, dict[str, Any]],
    suggestions: list[ReviewSuggestion],
) -> GlobalReviewDecision:
    issues: list[GlobalReviewIssue] = []
    blocked_suggestion_ids: set[str] = set()
    approved_suggestion_ids = [item.suggestion_id for item in suggestions]

    cell_targets: dict[tuple[int, str], dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for suggestion in suggestions:
        key = (suggestion.row_number, suggestion.column_name)
        cell_targets[key][json.dumps(to_jsonable(suggestion.suggested_value), ensure_ascii=False, sort_keys=True)].append(suggestion.suggestion_id)

    issue_index = 1
    for (row_number, column_name), values in cell_targets.items():
        if len(values) <= 1:
            continue
        related_ids = sorted({item for ids in values.values() for item in ids})
        blocked_suggestion_ids.update(related_ids)
        issues.append(
            GlobalReviewIssue(
                issue_id=_next_id("global", issue_index),
                issue_type="cross_block_conflict",
                severity="blocker",
                message=f"同一单元格 {row_number}/{column_name} 存在冲突建议",
                related_suggestion_ids=related_ids,
                row_numbers=[row_number],
                columns=[column_name],
            )
        )
        issue_index += 1

    preview_context = _overlay_suggestions(row_context, suggestions, blocked_suggestion_ids)
    for rule in rulebook.get("global_rules", []) or []:
        if not isinstance(rule, dict):
            continue
        rule_type = str(rule.get("type", "")).strip()
        severity = str(rule.get("severity", "warning")).strip() or "warning"

        if rule_type == "unique_by":
            columns = [canonical_column(str(item).strip()) for item in (rule.get("columns", []) or []) if str(item).strip()]
            seen: dict[tuple[str, ...], list[int]] = defaultdict(list)
            for row_number, row_data in preview_context.items():
                key = tuple(str(row_data.get(column, "")).strip() for column in columns)
                if any(key):
                    seen[key].append(row_number)
            for key, row_numbers in seen.items():
                if len(row_numbers) <= 1:
                    continue
                issues.append(
                    GlobalReviewIssue(
                        issue_id=_next_id("global", issue_index),
                        issue_type="uniqueness_conflict",
                        severity=severity,
                        message=str(rule.get("message", "全局唯一性冲突")),
                        row_numbers=sorted(row_numbers),
                        columns=columns,
                        details={"duplicate_key": key},
                    )
                )
                issue_index += 1

        if rule_type == "naming_consistency":
            column_name = canonical_column(str(rule.get("column", "")).strip())
            mode = str(rule.get("normalization", "strip_upper")).strip() or "strip_upper"
            variants: dict[str, set[str]] = defaultdict(set)
            variant_rows: dict[str, list[int]] = defaultdict(list)
            for row_number, row_data in preview_context.items():
                raw = str(row_data.get(column_name, "")).strip()
                if not raw:
                    continue
                normalized = _normalized_name(raw, mode)
                variants[normalized].add(raw)
                variant_rows[normalized].append(row_number)
            for normalized, values in variants.items():
                if len(values) <= 1:
                    continue
                issues.append(
                    GlobalReviewIssue(
                        issue_id=_next_id("global", issue_index),
                        issue_type="naming_inconsistency",
                        severity=severity,
                        message=str(rule.get("message", f"{column_name} 命名不一致")),
                        row_numbers=sorted(set(variant_rows[normalized])),
                        columns=[column_name],
                        details={"normalized": normalized, "variants": sorted(values)},
                    )
                )
                issue_index += 1

    if issues:
        for issue in issues:
            blocked_suggestion_ids.update(issue.related_suggestion_ids)
        approved_suggestion_ids = [item for item in approved_suggestion_ids if item not in blocked_suggestion_ids]
        status = "blocked" if any(issue.severity == "blocker" for issue in issues) else "manual_review"
        conclusion = "程序全局复核发现跨块矛盾或一致性问题"
    else:
        status = "approved"
        conclusion = "程序全局复核未发现阻断性冲突"

    return GlobalReviewDecision(
        status=status,
        conclusion=conclusion,
        issues=issues,
        approved_suggestion_ids=approved_suggestion_ids,
        blocked_suggestion_ids=sorted(blocked_suggestion_ids),
        source="program",
    )


def _build_global_summary(
    *,
    sheet_name: str,
    review_blocks: list[ReviewBlock],
    preflight_findings: list[ReviewFinding],
    local_findings: list[ReviewFinding],
    suggestions: list[ReviewSuggestion],
    global_decision: GlobalReviewDecision,
) -> dict[str, Any]:
    return {
        "sheet_name": sheet_name,
        "review_blocks": [block.to_dict() for block in review_blocks],
        "preflight_finding_count": len(preflight_findings),
        "local_finding_count": len(local_findings),
        "suggestion_count": len(suggestions),
        "suggestions_preview": [item.to_dict() for item in suggestions[:50]],
        "program_global_issues": [issue.to_dict() for issue in global_decision.issues],
    }


def _run_global_llm_review(
    *,
    sheet_name: str,
    summary: dict[str, Any],
    llm_settings: LLMSettings,
) -> dict[str, Any] | None:
    api_key = _api_key()
    if not api_key:
        return None
    return call_chat_json(
        api_key=api_key,
        api_url=llm_settings.api_url,
        model=llm_settings.model,
        system_prompt=build_global_review_system_prompt(),
        user_content=build_global_review_prompt_text(sheet_name=sheet_name, summary=summary),
        ssl_no_verify=llm_settings.ssl_no_verify,
        timeout=60,
        backend=llm_settings.backend,
    )


def _run_local_review_request(
    *,
    api_key: str,
    llm_settings: LLMSettings,
    llm_user_content: str,
    max_retries: int,
) -> dict[str, Any] | None:
    for _ in range(max(1, max_retries)):
        try:
            payload = call_chat_json(
                api_key=api_key,
                api_url=llm_settings.api_url,
                model=llm_settings.model,
                system_prompt=build_local_review_system_prompt(),
                user_content=llm_user_content,
                ssl_no_verify=llm_settings.ssl_no_verify,
                timeout=60,
                backend=llm_settings.backend,
            )
        except Exception:
            payload = None
        if payload:
            return payload
    return None


def _populate_local_review_payloads(
    *,
    block_states: list[dict[str, Any]],
    api_key: str,
    llm_settings: LLMSettings,
    max_retries: int,
    max_workers: int,
) -> None:
    pending_indexes = [
        index
        for index, state in enumerate(block_states)
        if state.get("should_run_targeted_llm") and state.get("llm_user_content")
    ]
    if not pending_indexes:
        return

    worker_count = min(max(1, max_workers), len(pending_indexes))
    if worker_count == 1:
        for index in pending_indexes:
            block_states[index]["llm_payload"] = _run_local_review_request(
                api_key=api_key,
                llm_settings=llm_settings,
                llm_user_content=str(block_states[index]["llm_user_content"]),
                max_retries=max_retries,
            )
        return

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        future_to_index = {
            executor.submit(
                _run_local_review_request,
                api_key=api_key,
                llm_settings=llm_settings,
                llm_user_content=str(block_states[index]["llm_user_content"]),
                max_retries=max_retries,
            ): index
            for index in pending_indexes
        }
        for future in as_completed(future_to_index):
            block_states[future_to_index[future]]["llm_payload"] = future.result()


def run_excel_review_pipeline(
    *,
    excel_path: Path,
    output_dir: Path | None = None,
    rag_corpus_dir: Path | None = None,
    review_rulebook_path: Path | None = None,
    structured_errors: list[StructuredError] | None = None,
    auto_apply: bool = True,
    allowed_fields: list[str] | None = None,
    max_retries: int | None = None,
    min_llm_confidence: float | None = None,
    rag_top_k: int | None = None,
    settings: ExcelAutofixSettings | None = None,
    llm_settings: LLMSettings | None = None,
) -> dict[str, Any]:
    base_settings = settings or ExcelAutofixSettings()
    service_settings = replace(
        base_settings,
        max_retries=int(max_retries if max_retries is not None else base_settings.max_retries),
        min_llm_confidence=float(min_llm_confidence if min_llm_confidence is not None else base_settings.min_llm_confidence),
        rag_top_k=int(rag_top_k if rag_top_k is not None else base_settings.rag_top_k),
        default_allowed_fields=list(allowed_fields if allowed_fields is not None else base_settings.default_allowed_fields),
    )
    selected_llm_settings = llm_settings or LLMSettings()
    resolved_output_dir = _resolve_review_output_dir(
        excel_path=excel_path,
        output_dir=output_dir,
        settings=service_settings,
    )
    resolved_rag_dir = (rag_corpus_dir or service_settings.rag_corpus_dir).resolve()
    resolved_rulebook_path = review_rulebook_path.expanduser().resolve() if review_rulebook_path else None

    resolved_output_dir.mkdir(parents=True, exist_ok=True)
    backup_file = resolved_output_dir / f"{excel_path.stem}_review_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}{excel_path.suffix}"
    shutil.copy2(excel_path, backup_file)

    header_row, headers, row_context, document_context, sheet_name = read_excel_context(excel_path)
    rulebook = load_review_rulebook(resolved_rulebook_path)
    normalized_rows = {row_number: dict(row_data) for row_number, row_data in row_context.items()}
    external_structured_errors = list(structured_errors or [])
    targeted_llm_mode = bool(external_structured_errors)
    preflight_findings: list[ReviewFinding] = _structured_errors_to_review_findings(external_structured_errors)
    preflight_suggestions: list[ReviewSuggestion] = []

    groups = build_business_groups(
        row_context=normalized_rows,
        document_context=document_context,
        rulebook=rulebook,
    )
    review_blocks, grouping_keys = build_review_blocks(
        row_context=normalized_rows,
        groups=groups,
        rulebook=rulebook,
    )

    chunks, rules_text, customer_preferences = load_local_rag_knowledge(resolved_rag_dir)
    retrieval_index = build_retrieval_index(chunks)

    all_local_findings: list[ReviewFinding] = list(preflight_findings)
    all_suggestions: list[ReviewSuggestion] = list(preflight_suggestions)
    llm_block_outputs: list[dict[str, Any]] = []
    finding_index = len(preflight_findings) + 1
    suggestion_index = len(preflight_suggestions) + 1
    api_key = _api_key()
    block_states: list[dict[str, Any]] = []

    for block in review_blocks:
        block_row_context = _slice_row_context(normalized_rows, block.row_numbers)
        block_structured_errors = _filter_structured_errors_for_rows(external_structured_errors, block.row_numbers)
        raw_block_allowed_target_cells = _allowed_target_cells(block_structured_errors) if targeted_llm_mode else None
        block_preflight_findings = _structured_errors_to_review_findings(
            block_structured_errors,
            review_block_id=block.block_id,
        )
        block_findings: list[ReviewFinding] = []
        block_suggestions: list[ReviewSuggestion] = []
        block_allowed_target_cells = raw_block_allowed_target_cells if targeted_llm_mode else None
        should_run_targeted_llm = not targeted_llm_mode or bool(block_allowed_target_cells)
        rag_hits = []
        if should_run_targeted_llm:
            rag_hits = retrieve_local_rag(
                chunks=chunks,
                headers=headers,
                row_context=block_row_context,
                document_context=document_context,
                structured_errors=block_structured_errors + _findings_to_structured_errors(block_findings),
                top_k=service_settings.rag_top_k,
                customer_preferences=customer_preferences,
                retrieval_index=retrieval_index,
            )

        llm_user_content = None
        if api_key and should_run_targeted_llm:
            llm_user_content = build_local_review_prompt_text(
                review_block={"block": block.to_dict(), "rows": to_jsonable(block_row_context)},
                document_context=document_context,
                local_findings=[item.to_dict() for item in block_preflight_findings + block_findings],
                preflight_suggestions=[],
                rag_hits=rag_hits,
                rulebook_excerpt=_select_rulebook_excerpt(rulebook, block_row_context),
            )
        block_states.append(
            {
                "block": block,
                "block_row_context": block_row_context,
                "block_preflight_findings": block_preflight_findings,
                "block_findings": block_findings,
                "block_suggestions": block_suggestions,
                "block_allowed_target_cells": block_allowed_target_cells,
                "rag_hits": rag_hits,
                "llm_user_content": llm_user_content,
                "should_run_targeted_llm": should_run_targeted_llm,
                "llm_payload": None,
            }
        )

    if api_key:
        _populate_local_review_payloads(
            block_states=block_states,
            api_key=api_key,
            llm_settings=selected_llm_settings,
            max_retries=max(1, service_settings.max_retries),
            max_workers=max(1, int(service_settings.review_batch_size or 1)),
        )

    for state in block_states:
        block = state["block"]
        block_row_context = state["block_row_context"]
        block_preflight_findings = state["block_preflight_findings"]
        block_findings = state["block_findings"]
        block_suggestions = state["block_suggestions"]
        rag_hits = state["rag_hits"]
        llm_payload = state["llm_payload"]
        llm_findings, llm_suggestions, suggestion_index = _parse_local_review_payload(
            payload=llm_payload,
            block=block,
            block_row_context=block_row_context,
            start_index=suggestion_index,
            allowed_target_cells=state["block_allowed_target_cells"],
        )
        all_local_findings.extend(block_preflight_findings)
        all_local_findings.extend(block_findings)
        all_local_findings.extend(llm_findings)
        all_suggestions.extend(block_suggestions)
        all_suggestions.extend(llm_suggestions)
        llm_block_outputs.append(
            {
                "block": block.to_dict(),
                "local_findings": [item.to_dict() for item in block_preflight_findings + block_findings],
                "rag_hits": rag_hits,
                "llm_output": llm_payload,
            }
        )

    all_suggestions = _dedupe_suggestions([item for item in all_suggestions if not _is_noop_suggestion(item)])
    program_global_decision = GlobalReviewDecision(
        status="approved",
        conclusion="已禁用全局复核，仅保留局部送审结果",
        issues=[],
        approved_suggestion_ids=[item.suggestion_id for item in all_suggestions],
        blocked_suggestion_ids=[],
        source="disabled",
    )
    global_llm_output = None

    review_cfg = ((rulebook.get("pipeline", {}) or {}).get("review", {}) or {})
    threshold = float(min_llm_confidence if min_llm_confidence is not None else review_cfg.get("auto_apply_confidence_threshold", 0.8))
    blocked_ids = set(program_global_decision.blocked_suggestion_ids)
    auto_apply_suggestions = [
        item for item in all_suggestions
        if item.action == "auto_fix" and item.confidence >= threshold and item.suggestion_id not in blocked_ids
    ]
    auto_apply_cells = {(item.row_number, item.column_name) for item in auto_apply_suggestions}
    manual_review_suggestions = [
        item
        for item in all_suggestions
        if item.suggestion_id not in {s.suggestion_id for s in auto_apply_suggestions}
        and (item.row_number, item.column_name) not in auto_apply_cells
    ]

    rag_ingestion_preview = build_rag_ingestion_records(
        sheet_name=sheet_name,
        row_context=normalized_rows,
        document_context=document_context,
        grouping_keys=grouping_keys,
        ingestion_policy=((rulebook.get("pipeline", {}) or {}).get("rag_ingestion", {}) or {}),
    )
    rag_ingestion_file = resolved_output_dir / f"{excel_path.stem}_rag_ingestion_preview.json"
    rag_ingestion_file.write_text(json.dumps(to_jsonable(rag_ingestion_preview), ensure_ascii=False, indent=2), encoding="utf-8")

    output_file = resolved_output_dir / f"{excel_path.stem}_reviewed{excel_path.suffix}"
    applied_changes: list[dict[str, Any]] = []
    rejected_changes: list[dict[str, Any]] = []
    if auto_apply and auto_apply_suggestions and program_global_decision.status == "approved":
        effective_allowed_fields = set(allowed_fields or service_settings.default_allowed_fields or headers.keys())
        applied_changes, rejected_changes = apply_patches(
            excel_in=excel_path,
            excel_out=output_file,
            patches=[item.to_field_patch() for item in auto_apply_suggestions],
            allowed_fields=effective_allowed_fields,
        )
    elif not output_file.exists() or not is_valid_excel_file(output_file):
        copy_excel_atomic(excel_path, output_file)

    if not is_valid_excel_file(output_file):
        raise RuntimeError(f"修复输出文件不是合法 Excel: {output_file}")

    status = "success"
    if manual_review_suggestions:
        status = "manual_review"

    audit_payload = {
        "status": status,
        "source_file": str(excel_path),
        "backup_file": str(backup_file),
        "output_file": str(output_file),
        "rulebook_path": str(resolved_rulebook_path) if resolved_rulebook_path else None,
        "sheet_name": sheet_name,
        "header_row": header_row,
        "preflight_findings": [item.to_dict() for item in preflight_findings],
        "preflight_suggestions": [item.to_dict() for item in preflight_suggestions],
        "local_findings": [item.to_dict() for item in all_local_findings],
        "all_suggestions": [item.to_dict() for item in all_suggestions],
        "auto_apply_suggestions": [item.to_dict() for item in auto_apply_suggestions],
        "manual_review_suggestions": [item.to_dict() for item in manual_review_suggestions],
        "program_global_review": program_global_decision.to_dict(),
        "global_llm_output": global_llm_output,
        "review_blocks": [item.to_dict() for item in review_blocks],
        "block_reviews": llm_block_outputs,
        "rag_ingestion_preview_file": str(rag_ingestion_file),
        "applied_changes": applied_changes,
        "rejected_changes": rejected_changes,
        "json_schemas": {
            "local_review": LOCAL_REVIEW_JSON_SCHEMA,
            "global_review": GLOBAL_REVIEW_JSON_SCHEMA,
        },
    }
    audit_log_file = resolved_output_dir / f"{excel_path.stem}_review_audit.json"
    audit_log_file.write_text(json.dumps(to_jsonable(audit_payload), ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "status": status,
        "source_file": str(excel_path),
        "backup_file": str(backup_file),
        "output_file": str(output_file),
        "audit_log_file": str(audit_log_file),
        "rag_ingestion_preview_file": str(rag_ingestion_file),
        "review_rulebook_path": str(resolved_rulebook_path) if resolved_rulebook_path else None,
        "effective_settings": {
            "allowed_fields": list(allowed_fields or service_settings.default_allowed_fields),
            "max_retries": service_settings.max_retries,
            "min_llm_confidence": threshold,
            "rag_top_k": service_settings.rag_top_k,
        },
        "global_review": program_global_decision.to_dict(),
        "global_llm_output": global_llm_output,
        "auto_apply_count": len(auto_apply_suggestions),
        "manual_review_count": len(manual_review_suggestions),
        "applied_change_count": len(applied_changes),
        "rollback_hint": {
            "backup_file": str(backup_file),
            "target_file": str(output_file),
        },
    }
