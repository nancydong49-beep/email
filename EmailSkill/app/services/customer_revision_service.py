from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from app.adapters.excel.workbook import apply_patches, canonical_column, normalize_header_key
from app.adapters.llm.chat_gateway import call_chat_json
from app.core.settings import LLMSettings, default_local_llm_api_key, env_flag_enabled
from app.domain.models.autofix import FieldPatch


Logger = Callable[[str], None]


@dataclass
class Patch:
    row_number: int
    column_name: str
    new_value: Any

    def to_field_patch(self) -> FieldPatch:
        return FieldPatch(
            row_number=self.row_number,
            column_name=self.column_name,
            new_value=self.new_value,
            reason="客户邮件修订指令",
            confidence=1.0,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


CUSTOMER_COLUMN_ALIASES = {
    normalize_header_key("3‘修饰"): "3'修饰",
    normalize_header_key("3’修饰"): "3'修饰",
    normalize_header_key("3'修饰"): "3'修饰",
    normalize_header_key("每管OD"): "每管OD值",
    normalize_header_key("OD值"): "每管OD值",
    normalize_header_key("od值"): "每管OD值",
    normalize_header_key("每管nmole"): "每管nmole值",
    normalize_header_key("nmole值"): "每管nmole值",
    normalize_header_key("nmole"): "每管nmole值",
}


def normalize_column_name(name: str) -> str:
    normalized = normalize_header_key(str(name or "").replace("‘", "'").replace("’", "'"))
    return CUSTOMER_COLUMN_ALIASES.get(normalized) or canonical_column(name)


def _contains_patch_instruction(text: str) -> bool:
    return bool(re.search(r"\d+\s*[:：]\s*[^:：,\n\r;；]+\s*[:：]\s*[^,，;；\n\r]+", text or ""))


def _rule_detect_customer_revision_intent(email_body: str) -> str:
    text = str(email_body or "").strip()
    if not text:
        return "unclear"

    if _contains_patch_instruction(text):
        return "revision_request"

    revision_keywords = (
        "需要修改",
        "请修改",
        "修改为",
        "改成",
        "改为",
        "帮我改",
        "还要改",
        "不对",
        "不正确",
        "有问题",
    )
    if any(keyword in text for keyword in revision_keywords):
        return "revision_request"

    lower_text = text.lower()
    confirmed_keywords = (
        "修改没问题",
        "没问题",
        "无问题",
        "可以继续",
        "请继续",
        "按这个来",
        "按这个",
        "确认",
        "可以",
        "没错",
        "ok",
        "okay",
    )
    if any(keyword in lower_text for keyword in confirmed_keywords):
        return "confirmed_ok"

    return "unclear"


def detect_customer_revision_intent(email_body: str) -> str:
    return _rule_detect_customer_revision_intent(email_body)


def _parse_patch_value(raw_value: str) -> Any:
    value = str(raw_value or "").strip()
    if re.fullmatch(r"[-+]?\d+", value):
        try:
            return int(value)
        except Exception:
            return value
    if re.fullmatch(r"[-+]?\d+\.\d+", value):
        try:
            return float(value)
        except Exception:
            return value
    return value


def _extract_customer_patches_by_rule(email_body: str) -> list[Patch]:
    patches: list[Patch] = []
    pattern = re.compile(r"(\d+)\s*[:：]\s*([^:：,\n\r;；]+?)\s*[:：]\s*([^,，;；\n\r]+)")
    for match in pattern.finditer(str(email_body or "")):
        row_text, column_text, value_text = [part.strip() for part in match.groups()]
        column_name = normalize_column_name(column_text)
        if not column_name:
            continue
        patches.append(
            Patch(
                row_number=int(row_text),
                column_name=column_name,
                new_value=_parse_patch_value(value_text),
            )
        )
    return patches


def extract_customer_patches(email_body: str) -> list[Patch]:
    return _extract_customer_patches_by_rule(email_body)


def _revision_llm_api_key() -> str:
    return (
        os.getenv("CUSTOMER_REVISION_LLM_API_KEY", "").strip()
        or os.getenv("MES_FIX_LLM_API_KEY", "").strip()
        or default_local_llm_api_key(disabled_env_vars=("CUSTOMER_REVISION_LLM_DISABLED",))
    )


def _revision_llm_settings() -> LLMSettings:
    default_settings = LLMSettings()
    return LLMSettings(
        api_url=os.getenv("CUSTOMER_REVISION_LLM_API_URL", default_settings.api_url).strip(),
        model=os.getenv("CUSTOMER_REVISION_LLM_MODEL", default_settings.model).strip(),
        backend=os.getenv("CUSTOMER_REVISION_LLM_BACKEND", default_settings.backend).strip().lower(),
        ssl_no_verify=env_flag_enabled("CUSTOMER_REVISION_LLM_SSL_NO_VERIFY")
        if os.getenv("CUSTOMER_REVISION_LLM_SSL_NO_VERIFY") is not None
        else default_settings.ssl_no_verify,
    )


def _coerce_llm_patches(raw_patches: Any) -> list[Patch]:
    if not isinstance(raw_patches, list):
        return []
    patches: list[Patch] = []
    for item in raw_patches:
        if not isinstance(item, dict):
            continue
        row_number = item.get("row_number")
        column_name = item.get("column_name")
        new_value = item.get("new_value")
        try:
            row_int = int(row_number)
        except Exception:
            continue
        normalized_column = normalize_column_name(str(column_name or ""))
        if not normalized_column:
            continue
        patches.append(
            Patch(
                row_number=row_int,
                column_name=normalized_column,
                new_value=_parse_patch_value(str(new_value)) if isinstance(new_value, str) else new_value,
            )
        )
    return patches


def _llm_customer_revision_decision(email_body: str, logger: Logger | None = None) -> dict[str, Any] | None:
    api_key = _revision_llm_api_key()
    if not api_key:
        return None

    text = str(email_body or "").strip()
    if not text:
        return {"intent": "unclear", "patches": [], "reason": "空邮件正文", "source": "llm"}

    settings = _revision_llm_settings()
    timeout = int(os.getenv("CUSTOMER_REVISION_LLM_TIMEOUT_SECONDS", "180").strip() or "180")
    system_prompt = "你是客户邮件修订指令抽取器，只输出JSON。"
    user_content = (
        "抽取 intent 和 patches。\n"
        "intent 只能是 revision_request / confirmed_ok / unclear。\n"
        "patches 每项必须包含 row_number, column_name, new_value。\n"
        "信息不完整时 patches 返回空数组。\n"
        "输出JSON格式："
        "{\"intent\":\"revision_request|confirmed_ok|unclear\","
        "\"confidence\":0到1,"
        "\"patches\":[{\"row_number\":14,\"column_name\":\"纯化方式\",\"new_value\":\"DSL\"}],"
        "\"reason\":\"简短原因\"}\n\n"
        f"客户回复正文：\n{text}"
    )
    try:
        parsed = call_chat_json(
            api_key=api_key,
            api_url=settings.api_url,
            model=settings.model,
            system_prompt=system_prompt,
            user_content=user_content,
            ssl_no_verify=settings.ssl_no_verify,
            timeout=timeout,
            backend=settings.backend,
            logger=logger,
        )
    except Exception as exc:
        if logger is not None:
            logger(f"客户修订LLM抽取失败: {exc}")
        return None
    if not parsed:
        return None
    intent = str(parsed.get("intent", "")).strip()
    if intent not in {"revision_request", "confirmed_ok", "unclear"}:
        return None
    try:
        confidence = float(parsed.get("confidence", 0.5) or 0.5)
    except Exception:
        confidence = 0.5
    return {
        "intent": intent,
        "confidence": confidence,
        "patches": [patch.to_dict() for patch in _coerce_llm_patches(parsed.get("patches"))],
        "reason": str(parsed.get("reason", "")).strip() or "LLM语义抽取",
        "source": "llm",
    }


def _llm_customer_revision_patch_only(email_body: str, logger: Logger | None = None) -> list[Patch] | None:
    api_key = _revision_llm_api_key()
    if not api_key:
        return None
    text = str(email_body or "").strip()
    if not text:
        return []
    settings = _revision_llm_settings()
    timeout = int(os.getenv("CUSTOMER_REVISION_LLM_TIMEOUT_SECONDS", "180").strip() or "180")
    system_prompt = (
        "你是客户邮件修订指令抽取器。"
        "只输出JSON对象，禁止解释性文本。"
        "仅抽取明确的Excel修改patch；没有明确修改就返回空数组。"
        "不要猜测缺失的行号、列名或新值。"
    )
    user_content = (
        "请从以下客户回复中抽取Excel修改patch。\n"
        "patches 中每个对象必须包含 row_number, column_name, new_value。\n"
        "若没有明确修改指令，返回 patches=[]。\n"
        "返回JSON格式：{\"patches\":[{\"row_number\":14,\"column_name\":\"纯化方式\",\"new_value\":\"DSL\"}]}\n\n"
        f"客户回复正文：\n{text}"
    )
    try:
        parsed = call_chat_json(
            api_key=api_key,
            api_url=settings.api_url,
            model=settings.model,
            system_prompt=system_prompt,
            user_content=user_content,
            ssl_no_verify=settings.ssl_no_verify,
            timeout=timeout,
            backend=settings.backend,
            logger=logger,
        )
    except Exception as exc:
        if logger is not None:
            logger(f"客户修订LLM二次抽取失败: {exc}")
        return None
    if not parsed:
        return None
    return _coerce_llm_patches(parsed.get("patches"))


def _patch_dicts_to_patches(items: Any) -> list[Patch]:
    return _coerce_llm_patches(items)


def patch_payloads_to_patches(items: Any) -> list[Patch]:
    return _patch_dicts_to_patches(items)


def apply_customer_patches_to_excel(
    base_excel_path: Path,
    patches: list[Patch],
    output_excel_path: Path,
) -> dict[str, Any]:
    if not patches:
        raise RuntimeError("未解析到客户修订 patch")
    if not base_excel_path.exists():
        raise RuntimeError(f"基础 Excel 不存在: {base_excel_path}")

    applied, rejected = apply_patches(
        excel_in=base_excel_path,
        excel_out=output_excel_path,
        patches=[patch.to_field_patch() for patch in patches],
        allowed_fields=set(),
    )
    if rejected:
        raise RuntimeError("客户修订 patch 应用失败: " + json.dumps(rejected, ensure_ascii=False))
    if not applied:
        raise RuntimeError("客户修订 patch 未产生有效修改")
    return {
        "base_excel_path": str(base_excel_path),
        "output_excel_path": str(output_excel_path),
        "patches": [patch.to_dict() for patch in patches],
        "applied_changes": applied,
    }


def handle_customer_revision_loop(email_message: Any, order_record: dict, logger: Logger | None = None) -> dict[str, Any]:
    body = str(
        getattr(email_message, "body_text", "")
        or getattr(email_message, "body", "")
        or (email_message.get("body_text", "") if isinstance(email_message, dict) else "")
    )
    llm_decision = _llm_customer_revision_decision(body, logger=logger)
    if llm_decision is None:
        return {
            "intent": "unclear",
            "patches": [],
            "order_status": str(order_record.get("status", "awaiting_customer_revision")),
            "source": "llm_unavailable",
            "reason": "LLM 未返回可用结果，未执行规则回退",
        }

    llm_patches = patch_payloads_to_patches(llm_decision.get("patches"))
    if not llm_patches and llm_decision["intent"] != "confirmed_ok":
        patch_only_patches = _llm_customer_revision_patch_only(body, logger=logger)
        if patch_only_patches:
            return {
                "intent": "revision_request",
                "confidence": max(float(llm_decision.get("confidence", 0.5) or 0.5), 0.5),
                "patches": [patch.to_dict() for patch in patch_only_patches],
                "reason": "LLM 二次抽取发现明确修改指令",
                "source": "llm_patch_only",
                "order_status": "awaiting_customer_revision",
            }

    if llm_decision["intent"] == "revision_request":
        return {
            **llm_decision,
            "patches": [patch.to_dict() for patch in llm_patches],
            "order_status": "awaiting_customer_revision",
        }
    if llm_decision["intent"] == "confirmed_ok":
        return {
            **llm_decision,
            "order_status": "customer_confirmed_excel_ok",
            "latest_customer_excel_path": str(order_record.get("latest_customer_excel_path") or order_record.get("attachment_path") or ""),
        }
    return {
        **llm_decision,
        "patches": [patch.to_dict() for patch in llm_patches],
        "order_status": str(order_record.get("status", "awaiting_customer_revision")),
    }
