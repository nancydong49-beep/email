from __future__ import annotations

import json
from typing import Any, Callable, Optional

from app.adapters.llm.chat_gateway import derive_langchain_base_url
from app.domain.models.autofix import StructuredError
from app.utils.serialization import to_jsonable


Logger = Callable[[str], None]


def build_autofix_system_prompt() -> str:
    return (
        "你是MES Excel自动修复决策器。"
        "你只能输出结构化JSON，不要输出解释文本。"
        "你只能给字段级patch，不能直接改文件。"
        "请严格依据业务规则、客户偏好、RAG片段。"
    )


def build_autofix_user_payload(
    *,
    structured_errors: list[StructuredError],
    row_context: dict[int, dict[str, Any]],
    document_context: dict[str, Any],
    allowed_fields: list[str],
    business_rules: str,
    customer_preferences: dict[str, Any],
    rag_hits: list[dict[str, Any]],
    min_confidence: float,
) -> dict[str, Any]:
    return {
        "task": "根据输入数据判断是否可自动修复Excel，并输出字段级patch",
        "constraints": {
            "allowed_fields": allowed_fields,
            "min_confidence": min_confidence,
            "do_not_guess": True,
            "no_noop_patch": True,
            "only_patch_when_value_needs_change": True,
            "if_not_reliable": "set can_auto_fix=false and put detail in issues",
            "patch_schema": {
                "row_number": "int",
                "column_name": "string",
                "new_value": "any",
                "reason": "string",
                "confidence": "0-1",
            },
            "structured_error_schema": {
                "row_number": "int|null",
                "column_name": "string|null",
                "error_type": "string",
                "raw_message": "string",
            },
        },
        "structured_errors": [item.to_dict() for item in structured_errors],
        "document_context": to_jsonable(document_context),
        "row_context": to_jsonable(row_context),
        "business_rules": business_rules,
        "customer_preferences": to_jsonable(customer_preferences),
        "rag_hits": to_jsonable(rag_hits),
        "output_schema": {
            "can_auto_fix": True,
            "confidence": 0.9,
            "reason": "",
            "patches": [],
            "issues": [],
        },
    }


def invoke_autofix_chain(
    *,
    api_key: str,
    api_url: str,
    model: str,
    structured_errors: list[StructuredError],
    row_context: dict[int, dict[str, Any]],
    document_context: dict[str, Any],
    allowed_fields: list[str],
    business_rules: str,
    customer_preferences: dict[str, Any],
    rag_hits: list[dict[str, Any]],
    min_confidence: float,
    timeout: int = 60,
    logger: Logger | None = None,
) -> Optional[dict[str, Any]]:
    
    '''
    langChain 集成：
    '''
    try:
        from langchain_core.output_parsers import JsonOutputParser
        from langchain_core.prompts import ChatPromptTemplate
        from langchain_openai import ChatOpenAI
    except ImportError as exc:
        raise RuntimeError("未安装 LangChain 依赖，请使用 `pip install -e .[langchain]`") from exc

    parser = JsonOutputParser()
    payload = build_autofix_user_payload(
        structured_errors=structured_errors,
        row_context=row_context,
        document_context=document_context,
        allowed_fields=allowed_fields,
        business_rules=business_rules,
        customer_preferences=customer_preferences,
        rag_hits=rag_hits,
        min_confidence=min_confidence,
    )
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", "{system_prompt}\n{format_instructions}"),
            ("user", "{user_payload}"),
        ]
    )
    client = ChatOpenAI(
        api_key=api_key,
        model=model,
        base_url=derive_langchain_base_url(api_url),
        temperature=0,
        timeout=timeout,
        max_retries=0,
    )
    chain = prompt | client | parser

    try:
        result = chain.invoke(
            {
                "system_prompt": build_autofix_system_prompt(),
                "format_instructions": parser.get_format_instructions(),
                "user_payload": json.dumps(payload, ensure_ascii=False),
            }
        )
    except Exception as exc:
        if logger is not None:
            logger(f"LangChain autofix chain 调用失败: {exc}")
        return None

    return result if isinstance(result, dict) else None
