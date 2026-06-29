from __future__ import annotations

import json
from typing import Any

from app.utils.serialization import to_jsonable


LOCAL_REVIEW_JSON_SCHEMA: dict[str, Any] = {
    "review_status": "approved|manual_review|blocked",
    "summary": "string",
    "suggestions": [
        {
            "row_number": 15,
            "column_name": "纯化方式",
            "suggested_value": "HPLC",
            "reason": "修饰列非空时纯化方式必须为HPLC",
            "confidence": 0.98,
            "action": "auto_fix|manual_review",
            "source_rule_ids": ["row-hplc-when-modified"],
        }
    ],
    "issues": [
        {
            "rule_id": "string",
            "severity": "info|warning|high|blocker",
            "message": "string",
            "row_numbers": [15],
            "columns": ["纯化方式"],
        }
    ],
}


GLOBAL_REVIEW_JSON_SCHEMA: dict[str, Any] = {
    "status": "approved|manual_review|blocked",
    "conclusion": "string",
    "issues": [
        {
            "issue_type": "duplicate|uniqueness_conflict|naming_inconsistency|cross_block_conflict",
            "severity": "warning|high|blocker",
            "message": "string",
            "related_suggestion_ids": ["sug-1"],
            "row_numbers": [15, 18],
            "columns": ["引物名称"],
        }
    ],
    "approved_suggestion_ids": ["sug-1"],
    "blocked_suggestion_ids": ["sug-2"],
}


def build_local_review_system_prompt() -> str:
    return (
        "你是 Excel 入 RAG 前送审系统的局部审核器，当前任务是 LLM + RAG 辅助修复。"
        "你只能审核当前送来的一个小块，不允许重审整表。"
        "你只能输出结构化 JSON，不要输出解释性散文。"
        "你不能重写表格，只能输出字段级修改建议。"
        "优先依据 RAG 召回规则、当前块数据和单据上下文进行纠错。"
        "当 MES 明确报错且 RAG 规则已经给出清晰修复口径时，必须输出 suggestion，不要只写 issue。"
        "如果一个块里同时存在可确定修复的报错字段和其他不确定项，必须先为可确定字段输出 patch，再把其余项标成 manual_review。"
        "如果一个块中有多个明确报错字段且规则口径都清晰，必须一次性覆盖所有这些明确报错字段，不能只修其中一部分。"
        "禁止输出新旧值相同的noop建议。"
        "如果证据不足，必须给 manual_review，而不是猜测。"
    )


def build_local_review_user_payload(
    *,
    review_block: dict[str, Any],
    document_context: dict[str, Any],
    local_findings: list[dict[str, Any]],
    preflight_suggestions: list[dict[str, Any]],
    rag_hits: list[dict[str, Any]],
    rulebook_excerpt: dict[str, Any],
) -> dict[str, Any]:
    return {
        "task": "审核一个最多5行窗口或一个小业务组，输出结构化修改建议",
        "scope_notice": "只能处理当前块，不要重写整表，不要输出块外建议",
        "hard_constraints": {
            "must_output_primer_type_fix_when_sequence_is_unambiguous": True,
            "no_noop_suggestions": True,
            "no_guess_when_sequence_type_is_ambiguous": True,
            "must_emit_patch_for_mes_validation_when_rule_is_clear": True,
            "must_not_return_issue_only_for_clear_mes_validation": True,
            "must_cover_all_clear_mes_validation_fields_in_block": True,
        },
        "review_block": to_jsonable(review_block),
        "document_context": to_jsonable(document_context),
        "local_findings": to_jsonable(local_findings),
        "preflight_suggestions": to_jsonable(preflight_suggestions),
        "rag_hits": to_jsonable(rag_hits),
        "rulebook_excerpt": to_jsonable(rulebook_excerpt),
        "output_schema": LOCAL_REVIEW_JSON_SCHEMA,
    }


def build_local_review_prompt_text(
    *,
    review_block: dict[str, Any],
    document_context: dict[str, Any],
    local_findings: list[dict[str, Any]],
    preflight_suggestions: list[dict[str, Any]],
    rag_hits: list[dict[str, Any]],
    rulebook_excerpt: dict[str, Any],
) -> str:
    return json.dumps(
        build_local_review_user_payload(
            review_block=review_block,
            document_context=document_context,
            local_findings=local_findings,
            preflight_suggestions=preflight_suggestions,
            rag_hits=rag_hits,
            rulebook_excerpt=rulebook_excerpt,
        ),
        ensure_ascii=False,
        separators=(",", ":"),
    )


def build_global_review_system_prompt() -> str:
    return (
        "你是 Excel 入 RAG 前送审系统的全局复核器。"
        "你不能重审整表，也不能新增字段级改单。"
        "你只能基于程序汇总出的全表异常摘要检查重复、唯一性冲突、命名不一致和跨块矛盾。"
        "你只能输出结构化 JSON。"
    )


def build_global_review_user_payload(
    *,
    sheet_name: str,
    summary: dict[str, Any],
) -> dict[str, Any]:
    return {
        "task": "基于全表异常摘要进行全局一致性复核",
        "sheet_name": sheet_name,
        "summary": to_jsonable(summary),
        "constraints": {
            "no_full_table_review": True,
            "no_new_patch_generation": True,
            "only_summary_based_consistency_review": True,
        },
        "output_schema": GLOBAL_REVIEW_JSON_SCHEMA,
    }


def build_global_review_prompt_text(
    *,
    sheet_name: str,
    summary: dict[str, Any],
) -> str:
    return json.dumps(
        build_global_review_user_payload(
            sheet_name=sheet_name,
            summary=summary,
        ),
        ensure_ascii=False,
        separators=(",", ":"),
    )
