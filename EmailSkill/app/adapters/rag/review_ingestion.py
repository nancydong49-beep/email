from __future__ import annotations

import hashlib
from typing import Any


def _mask_name(value: str) -> str:
    text = str(value or "").strip()
    if len(text) <= 1:
        return text
    if len(text) == 2:
        return text[0] + "*"
    return text[0] + "*" * (len(text) - 2) + text[-1]


def _mask_phone(value: str) -> str:
    text = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(text) < 7:
        return "***"
    return f"{text[:3]}****{text[-4:]}"


def _mask_email(value: str) -> str:
    text = str(value or "").strip()
    if "@" not in text:
        return "***"
    local, domain = text.split("@", 1)
    local = local[:2] + "***" if local else "***"
    return f"{local}@{domain}"


def _mask_address(value: str) -> str:
    text = str(value or "").strip()
    if len(text) <= 6:
        return "***"
    return text[:3] + "***" + text[-3:]


MASKERS = {
    "mask_name": _mask_name,
    "mask_phone": _mask_phone,
    "mask_email": _mask_email,
    "mask_address": _mask_address,
}


def mask_value(column_name: str, value: Any, sensitive_columns: dict[str, str]) -> Any:
    if value in (None, "", []):
        return value
    masker_name = str((sensitive_columns or {}).get(column_name, "")).strip()
    masker = MASKERS.get(masker_name)
    if masker is None:
        return value
    return masker(str(value))


def build_rag_ingestion_records(
    *,
    sheet_name: str,
    row_context: dict[int, dict[str, Any]],
    document_context: dict[str, Any],
    grouping_keys: dict[int, str],
    ingestion_policy: dict[str, Any],
) -> list[dict[str, Any]]:
    embedding_columns = [str(item).strip() for item in ingestion_policy.get("embedding_columns", []) if str(item).strip()]
    metadata_columns = [str(item).strip() for item in ingestion_policy.get("metadata_columns", []) if str(item).strip()]
    excluded_columns = {str(item).strip() for item in ingestion_policy.get("excluded_columns", []) if str(item).strip()}
    sensitive_columns = {str(key).strip(): str(value).strip() for key, value in (ingestion_policy.get("sensitive_columns", {}) or {}).items()}

    records: list[dict[str, Any]] = []
    for row_number, row_data in sorted(row_context.items()):
        embedding_parts: list[str] = []
        metadata: dict[str, Any] = {
            "sheet_name": sheet_name,
            "row_number": row_number,
            "group_key": grouping_keys.get(row_number, "ungrouped"),
        }
        masked_fields: dict[str, Any] = {}

        for column_name, value in row_data.items():
            if column_name in excluded_columns:
                continue
            masked_value = mask_value(column_name, value, sensitive_columns)
            if column_name in sensitive_columns:
                masked_fields[column_name] = masked_value
            if column_name in embedding_columns and masked_value not in (None, "", []):
                embedding_parts.append(f"{column_name}: {masked_value}")
            if column_name in metadata_columns:
                metadata[column_name] = masked_value

        for column_name in metadata_columns:
            if column_name in metadata:
                continue
            if column_name in document_context:
                metadata[column_name] = mask_value(column_name, document_context.get(column_name), sensitive_columns)

        embedding_text = "\n".join(embedding_parts).strip()
        raw_fingerprint = f"{sheet_name}|{row_number}|{embedding_text}"
        record_id = hashlib.sha1(raw_fingerprint.encode("utf-8")).hexdigest()
        records.append(
            {
                "record_id": record_id,
                "embedding_text": embedding_text,
                "metadata": metadata,
                "excluded_columns": sorted(excluded_columns),
                "masked_fields": masked_fields,
            }
        )
    return records

