from __future__ import annotations

import json
import os
from typing import Any

from app.adapters.llm.chat_gateway import call_chat_json
from app.adapters.llm.langchain_autofix_chain import build_autofix_system_prompt, build_autofix_user_payload, invoke_autofix_chain
from app.core.settings import LLMSettings, default_local_llm_api_key
from app.domain.models.autofix import FieldPatch, LLMDecision, StructuredError


def _api_key() -> str:
    return (
        os.getenv("MES_FIX_LLM_API_KEY", "").strip()
        or default_local_llm_api_key(disabled_env_vars=("MES_FIX_LLM_DISABLED",))
    )


def _parse_decision_payload(parsed: dict[str, Any]) -> LLMDecision:
    patches: list[FieldPatch] = []
    for patch_data in parsed.get("patches", []) or []:
        if not isinstance(patch_data, dict):
            continue
        try:
            patches.append(
                FieldPatch(
                    row_number=int(patch_data.get("row_number")),
                    column_name=str(patch_data.get("column_name", "")).strip(),
                    new_value=patch_data.get("new_value"),
                    reason=str(patch_data.get("reason", "")).strip(),
                    confidence=float(patch_data.get("confidence", 0.0)),
                )
            )
        except Exception:
            continue

    issues: list[StructuredError] = []
    for issue_data in parsed.get("issues", []) or []:
        if not isinstance(issue_data, dict):
            continue
        issues.append(
            StructuredError(
                row_number=issue_data.get("row_number") if isinstance(issue_data.get("row_number"), int) else None,
                column_name=issue_data.get("column_name") if isinstance(issue_data.get("column_name"), str) else None,
                error_type=str(issue_data.get("error_type", "unknown")),
                raw_message=str(issue_data.get("raw_message", "")),
            )
        )
    return LLMDecision(
        can_auto_fix=bool(parsed.get("can_auto_fix", False)),
        confidence=float(parsed.get("confidence", 0.0)),
        reason=str(parsed.get("reason", "")).strip() or "LLM未说明原因",
        patches=patches,
        issues=issues,
    )


def call_fix_decision(
    *,
    structured_errors: list[StructuredError],
    row_context: dict[int, dict[str, Any]],
    document_context: dict[str, Any],
    allowed_fields: list[str],
    business_rules: str,
    customer_preferences: dict[str, Any],
    rag_hits: list[dict[str, Any]],
    min_confidence: float,
    settings: LLMSettings | None = None,
) -> LLMDecision:
    api_key = _api_key()
    if not api_key:
        return LLMDecision(False, 0.0, "LLM已显式禁用", [], [])

    llm_settings = settings or LLMSettings()
    system_prompt = build_autofix_system_prompt()
    user_payload = build_autofix_user_payload(
        structured_errors=structured_errors,
        row_context=row_context,
        document_context=document_context,
        allowed_fields=allowed_fields,
        business_rules=business_rules,
        customer_preferences=customer_preferences,
        rag_hits=rag_hits,
        min_confidence=min_confidence,
    )

    try:
        parsed: dict[str, Any] | None = None
        selected_backend = str(llm_settings.backend or "native").strip().lower()
        if selected_backend == "auto":
            selected_backend = "native"

        if selected_backend == "langchain":
            parsed = invoke_autofix_chain(
                api_key=api_key,
                api_url=llm_settings.api_url,
                model=llm_settings.model,
                structured_errors=structured_errors,
                row_context=row_context,
                document_context=document_context,
                allowed_fields=allowed_fields,
                business_rules=business_rules,
                customer_preferences=customer_preferences,
                rag_hits=rag_hits,
                min_confidence=min_confidence,
                timeout=60,
            )
            if parsed:
                return _parse_decision_payload(parsed)
            return LLMDecision(False, 0.0, "LangChain chain 未返回可解析JSON", [], [])

        parsed = call_chat_json(
            api_key=api_key,
            api_url=llm_settings.api_url,
            model=llm_settings.model,
            system_prompt=system_prompt,
            user_content=json.dumps(user_payload, ensure_ascii=False),
            ssl_no_verify=llm_settings.ssl_no_verify,
            timeout=60,
            backend=selected_backend,
        )
        if not parsed:
            return LLMDecision(False, 0.0, "LLM返回非JSON", [], [])
        return _parse_decision_payload(parsed)
    except Exception as exc:
        return LLMDecision(False, 0.0, f"LLM调用失败: {exc}", [], [])
