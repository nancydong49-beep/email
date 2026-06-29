from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from app.domain.models.autofix import StructuredError
from app.utils.serialization import to_jsonable

SOURCE_PRIORITY = {
    "rules": 1.0,
    "history": 0.75,
    "preferences": 0.45,
}

QUERY_SOURCE_BOOST = {
    "row": {"rules": 1.3, "history": 0.9, "preferences": 0.4},
    "column_issue": {"rules": 1.5, "history": 1.2},
    "document_field": {"preferences": 1.2, "rules": 0.5},
    "error_type": {"rules": 1.1, "history": 1.1},
    "customer": {"preferences": 1.8, "history": 0.4},
}

ERROR_TYPE_PATTERNS = {
    "modifier_case": ("小写", "大写", "大小写", "修饰"),
    "purification": ("纯化方式", "hplc", "纯化"),
    "missing_required": ("为空", "空白", "缺失", "必填"),
}


def tokenize(text: str) -> set[str]:
    return {token.lower() for token in re.findall(r"[A-Za-z0-9_\u4e00-\u9fff']+", text or "") if token.strip()}


def _load_json_if_exists(path: Path, default: Any) -> Any:
    if not path.exists() or not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _attach_chunk_index(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for index, chunk in enumerate(chunks):
        tokens = tokenize(str(chunk.get("text", "")))
        chunk["_chunk_id"] = index
        chunk["_tokens"] = tokens
        chunk["_token_count"] = len(tokens)
    return chunks


def build_retrieval_index(chunks: list[dict[str, Any]]) -> dict[str, Any]:
    token_to_chunk_ids: dict[str, set[int]] = defaultdict(set)
    source_to_chunk_ids: dict[str, set[int]] = defaultdict(set)

    for index, chunk in enumerate(chunks):
        chunk_id = int(chunk.get("_chunk_id", index))
        for token in chunk.get("_tokens", set()) or set():
            token_to_chunk_ids[str(token)].add(chunk_id)
        source_to_chunk_ids[str(chunk.get("source_type", "unknown"))].add(chunk_id)

    return {
        "token_to_chunk_ids": {token: sorted(chunk_ids) for token, chunk_ids in token_to_chunk_ids.items()},
        "source_to_chunk_ids": {source: sorted(chunk_ids) for source, chunk_ids in source_to_chunk_ids.items()},
        "chunk_count": len(chunks),
    }


def _infer_error_types(*values: Any) -> list[str]:
    text = " ".join(str(value or "") for value in values).lower()
    matched: list[str] = []
    for error_type, keywords in ERROR_TYPE_PATTERNS.items():
        if any(keyword in text for keyword in keywords):
            matched.append(error_type)
    return matched or ["generic"]


def _extract_field_scope(text: str, known_columns: set[str]) -> list[str]:
    return sorted(column for column in known_columns if column and column in text)


def _split_rule_sections(text: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    current_title = "规则"
    buffer: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if re.match(r"^#+\s*", line):
            if buffer:
                sections.append((current_title, "\n".join(buffer)))
                buffer = []
            current_title = re.sub(r"^#+\s*", "", line).strip() or "规则"
            continue
        buffer.append(line)
    if buffer:
        sections.append((current_title, "\n".join(buffer)))
    return sections


def _split_rule_items(section_text: str) -> list[str]:
    items: list[str] = []
    current: list[str] = []
    for raw_line in section_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if re.match(r"^(?:\d+[.)]|[-*])\s*", line):
            if current:
                items.append(" ".join(current).strip())
            current = [re.sub(r"^(?:\d+[.)]|[-*])\s*", "", line).strip()]
        else:
            current.append(line)
    if current:
        items.append(" ".join(current).strip())
    return items


def _build_rule_chunks(rule_file: Path, rules_text: str, known_columns: set[str]) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    index = 0
    for title, body in _split_rule_sections(rules_text):
        for item in _split_rule_items(body):
            if not item:
                continue
            index += 1
            field_scope = _extract_field_scope(f"{title} {item}", known_columns)
            error_types = _infer_error_types(title, item, " ".join(field_scope))
            chunks.append(
                {
                    "source": str(rule_file),
                    "source_type": "rules",
                    "text": f"[规则] {title}\n{item}",
                    "metadata": {
                        "chunk_id": f"rules-{index}",
                        "section_title": title,
                        "field_scope": field_scope,
                        "error_types": error_types,
                    },
                }
            )
    return chunks


def _build_history_chunks(history_file: Path, known_columns: set[str]) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    if not history_file.exists():
        return chunks

    seen_fingerprints: set[tuple[Any, ...]] = set()
    for index, raw_line in enumerate(history_file.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except Exception:
            record = {"raw_message": line}

        column_name = record.get("column_name")
        reason = record.get("reason", "")
        fingerprint = (
            record.get("column_name"),
            record.get("old_value"),
            record.get("new_value"),
            str(reason).strip(),
        )
        if fingerprint in seen_fingerprints:
            continue
        seen_fingerprints.add(fingerprint)

        field_scope = _extract_field_scope(
            " ".join(
                [
                    str(column_name or ""),
                    str(reason or ""),
                    str(record.get("raw_message", "")),
                ]
            ),
            known_columns,
        )
        error_types = _infer_error_types(
            record.get("error_type"),
            record.get("raw_message"),
            reason,
            record.get("column_name"),
        )
        text = json.dumps(
            {
                "kind": "historical_fix",
                "column_name": column_name,
                "old_value": record.get("old_value"),
                "new_value": record.get("new_value"),
                "reason": reason,
                "error_type": record.get("error_type"),
                "input_file": record.get("input_file"),
            },
            ensure_ascii=False,
        )
        chunks.append(
            {
                "source": str(history_file),
                "source_type": "history",
                "text": text,
                "metadata": {
                    "chunk_id": f"history-{index}",
                    "column_name": column_name,
                    "row_number": record.get("row_number"),
                    "field_scope": field_scope,
                    "error_types": error_types,
                    "customer_key": record.get("customer_key"),
                },
            }
        )
    return chunks


def _build_preference_chunks(preference_file: Path, preferences: dict[str, Any]) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for customer in preferences.get("customers", []) if isinstance(preferences, dict) else []:
        customer_key = str(customer.get("customer_key", "unknown")).strip() or "unknown"
        chunks.append(
            {
                "source": str(preference_file),
                "source_type": "preferences",
                "text": json.dumps(customer, ensure_ascii=False),
                "metadata": {
                    "customer_key": customer_key,
                    "chunk_id": f"preferences-{customer_key}",
                    "error_types": [],
                    "field_scope": [],
                },
            }
        )
    return chunks


def load_local_rag_knowledge(rag_corpus_dir: Path) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    rule_file = rag_corpus_dir / "mes_import_rules.md"
    history_file = rag_corpus_dir / "historical_error_fixes.jsonl"
    preference_file = rag_corpus_dir / "customer_preferences.json"

    rules_text = rule_file.read_text(encoding="utf-8") if rule_file.exists() else ""
    preferences = _load_json_if_exists(preference_file, {})

    known_columns: set[str] = set()
    known_columns.update({"5'修饰", "3'修饰", "纯化方式", "引物种类", "引物名称", "引物序列", "引物ID", "每管OD值", "每管nmole值", "干粉/液体", "溶解浓度(uM)"})

    chunks: list[dict[str, Any]] = []
    if rules_text:
        chunks.extend(_build_rule_chunks(rule_file, rules_text, known_columns))
    chunks.extend(_build_history_chunks(history_file, known_columns))
    chunks.extend(_build_preference_chunks(preference_file, preferences))

    return _attach_chunk_index(chunks), rules_text, preferences


def _detect_customer_keys(
    row_context: dict[int, dict[str, Any]],
    document_context: dict[str, Any],
    preferences: dict[str, Any],
) -> list[str]:
    if not isinstance(preferences, dict):
        return []
    known_keys = [str(customer.get("customer_key", "")).strip() for customer in preferences.get("customers", [])]
    haystack_parts = [str(value or "") for value in document_context.values()]
    haystack_parts.extend(str(value or "") for row in row_context.values() for value in row.values())
    haystack = " ".join(haystack_parts).lower()
    matched = [key for key in known_keys if key and key.lower() != "default" and key.lower() in haystack]
    if matched:
        return sorted(set(matched))
    return [key for key in known_keys if key.lower() == "default"]


def build_rag_queries(
    *,
    headers: dict[str, int],
    row_context: dict[int, dict[str, Any]],
    document_context: dict[str, Any],
    structured_errors: list[StructuredError],
    customer_preferences: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    queries: list[dict[str, Any]] = []
    compact_document = {key: to_jsonable(value) for key, value in document_context.items() if value not in (None, "", [])}

    for row_number, row_data in row_context.items():
        compact_row = {key: to_jsonable(value) for key, value in row_data.items() if value not in (None, "", [])}
        if not compact_row:
            continue
        queries.append(
            {
                "query_type": "row",
                "text": json.dumps({"row_number": row_number, "row": compact_row}, ensure_ascii=False),
                "weight": 1.45,
                "row_number": row_number,
                "column_names": sorted(compact_row.keys()),
                "error_types": _infer_error_types(*compact_row.keys(), *compact_row.values()),
            }
        )

    for field_name, value in compact_document.items():
        queries.append(
            {
                "query_type": "document_field",
                "text": json.dumps({"field_name": field_name, "value": to_jsonable(value)}, ensure_ascii=False),
                "weight": 1.2,
                "column_name": field_name,
                "column_names": [field_name],
                "error_types": _infer_error_types(field_name, value),
            }
        )

    seen_error_types: set[str] = set()
    for issue in structured_errors:
        queries.append(
            {
                "query_type": "column_issue",
                "text": json.dumps(to_jsonable(issue.to_dict()), ensure_ascii=False),
                "weight": 1.9,
                "column_name": issue.column_name,
                "column_names": [issue.column_name] if issue.column_name else [],
                "error_types": [issue.error_type] if issue.error_type else [],
                "raw_message": str(issue.raw_message or "").strip(),
            }
        )
        if issue.error_type and issue.error_type not in seen_error_types:
            seen_error_types.add(issue.error_type)
            queries.append(
                {
                    "query_type": "error_type",
                    "text": json.dumps(
                        to_jsonable({"error_type": issue.error_type, "column_name": issue.column_name}),
                        ensure_ascii=False,
                    ),
                    "weight": 1.4,
                    "column_name": issue.column_name,
                    "column_names": [issue.column_name] if issue.column_name else [],
                    "error_types": [issue.error_type],
                }
            )

    for customer_key in _detect_customer_keys(row_context, document_context, customer_preferences or {}):
        queries.append(
            {
                "query_type": "customer",
                "text": json.dumps({"customer_key": customer_key}, ensure_ascii=False),
                "weight": 1.5,
                "customer_key": customer_key,
                "column_names": [],
                "error_types": [],
            }
        )

    return queries


def _query_tokens_with_cache(queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compiled: list[dict[str, Any]] = []
    for query in queries:
        query_tokens = tokenize(query["text"])
        if not query_tokens:
            continue
        compiled.append(
            {
                **query,
                "tokens": query_tokens,
                "token_count": len(query_tokens),
            }
        )
    return compiled


def _candidate_chunk_ids(
    queries: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
    retrieval_index: dict[str, Any] | None,
) -> set[int]:
    if not retrieval_index:
        return {int(chunk.get("_chunk_id", index)) for index, chunk in enumerate(chunks)}

    token_index = retrieval_index.get("token_to_chunk_ids", {}) if isinstance(retrieval_index, dict) else {}
    candidate_ids: set[int] = set()
    for query in queries:
        for token in query.get("tokens", set()) or set():
            candidate_ids.update(token_index.get(str(token), []))

    if candidate_ids:
        return candidate_ids
    return {int(chunk.get("_chunk_id", index)) for index, chunk in enumerate(chunks)}


def _score_chunk(chunk: dict[str, Any], queries: list[dict[str, Any]]) -> tuple[float, dict[str, Any]]:
    chunk_tokens = chunk.get("_tokens")
    if not isinstance(chunk_tokens, set):
        chunk_tokens = tokenize(str(chunk.get("text", "")))
    if not chunk_tokens:
        return 0.0, {"query_types": [], "columns": [], "error_types": [], "customer_keys": []}

    metadata = chunk.get("metadata", {}) or {}
    field_scope = {item for item in metadata.get("field_scope", []) if item}
    error_types = {item for item in metadata.get("error_types", []) if item}
    chunk_source = str(chunk.get("source_type", ""))

    total_score = SOURCE_PRIORITY.get(chunk_source, 0.2)
    matched_query_types: set[str] = set()
    matched_columns: set[str] = set()
    matched_error_types: set[str] = set()
    matched_customer_keys: set[str] = set()
    for query in queries:
        overlap_tokens = query["tokens"].intersection(chunk_tokens)
        if not overlap_tokens:
            continue

        matched_query_types.add(str(query.get("query_type", "")))
        overlap_ratio = len(overlap_tokens) / max(1, min(query["token_count"], len(chunk_tokens)))
        score = overlap_ratio * 10.0 * float(query.get("weight", 1.0))
        score += QUERY_SOURCE_BOOST.get(str(query.get("query_type", "")), {}).get(chunk_source, 0.0)

        query_columns = {item for item in query.get("column_names", []) if item}
        if query.get("column_name") and metadata.get("column_name") == query.get("column_name"):
            score += 3.0
            matched_columns.add(str(query.get("column_name")))
        if query_columns and field_scope.intersection(query_columns):
            score += 2.2
            matched_columns.update(field_scope.intersection(query_columns))

        query_error_types = {item for item in query.get("error_types", []) if item}
        if query_error_types and error_types.intersection(query_error_types):
            score += 2.0
            matched_error_types.update(error_types.intersection(query_error_types))

        raw_message = str(query.get("raw_message", "")).strip()
        if raw_message and raw_message in str(chunk.get("text", "")):
            score += 12.0

        if query.get("customer_key") and metadata.get("customer_key") == query.get("customer_key"):
            score += 3.5
            matched_customer_keys.add(str(query.get("customer_key")))

        total_score += score
    return total_score, {
        "query_types": sorted(item for item in matched_query_types if item),
        "columns": sorted(item for item in matched_columns if item),
        "error_types": sorted(item for item in matched_error_types if item),
        "customer_keys": sorted(item for item in matched_customer_keys if item),
    }


def _source_budgets(top_k: int) -> dict[str, int]:
    if top_k <= 1:
        return {"rules": 1}
    budgets = {
        "rules": max(1, top_k // 3),
        "history": max(1, top_k // 4),
    }
    if top_k >= 5:
        budgets["preferences"] = 1
    return budgets


def _selected_chunk_payload(
    *,
    score: float,
    chunk: dict[str, Any],
    match_summary: dict[str, Any],
    candidate_count: int,
    total_chunks: int,
    query_count: int,
) -> dict[str, Any]:
    return {
        "source": chunk.get("source"),
        "source_type": chunk.get("source_type"),
        "text": chunk.get("text"),
        "metadata": chunk.get("metadata", {}),
        "score": round(score, 4),
        "match_summary": match_summary,
        "retrieval_stats": {
            "candidate_chunks": candidate_count,
            "total_chunks": total_chunks,
            "query_count": query_count,
        },
    }


def _required_exact_error_hits(
    scored: list[tuple[float, int, dict[str, Any], dict[str, Any]]],
    structured_errors: list[StructuredError],
) -> list[tuple[float, int, dict[str, Any], dict[str, Any]]]:
    required: list[tuple[float, int, dict[str, Any], dict[str, Any]]] = []
    seen_keys: set[tuple[str, str]] = set()

    for issue in structured_errors:
        raw_message = str(issue.raw_message or "").strip()
        if not raw_message:
            continue

        issue_column = str(issue.column_name or "").strip()
        exact_matches: list[tuple[float, int, dict[str, Any], dict[str, Any]]] = []
        for item in scored:
            _, _, chunk, _ = item
            if str(chunk.get("source_type", "")) != "rules":
                continue
            if raw_message not in str(chunk.get("text", "")):
                continue
            field_scope = {
                str(field)
                for field in ((chunk.get("metadata", {}) or {}).get("field_scope", []) or [])
                if str(field).strip()
            }
            if issue_column and field_scope and issue_column not in field_scope:
                continue
            exact_matches.append(item)

        if not exact_matches:
            continue

        exact_matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
        best = exact_matches[0]
        key = (str(best[2].get("source")), str(best[2].get("text")))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        required.append(best)

    return required


def retrieve_local_rag(
    *,
    chunks: list[dict[str, Any]],
    headers: dict[str, int],
    row_context: dict[int, dict[str, Any]],
    document_context: dict[str, Any],
    structured_errors: list[StructuredError],
    top_k: int,
    customer_preferences: dict[str, Any] | None = None,
    retrieval_index: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    queries = _query_tokens_with_cache(
        build_rag_queries(
            headers=headers,
            row_context=row_context,
            document_context=document_context,
            structured_errors=structured_errors,
            customer_preferences=customer_preferences,
        )
    )
    scored: list[tuple[float, int, dict[str, Any], dict[str, Any]]] = []
    candidate_ids = _candidate_chunk_ids(queries, chunks, retrieval_index)

    for index, chunk in enumerate(chunks):
        chunk_id = int(chunk.get("_chunk_id", index))
        if chunk_id not in candidate_ids:
            continue
        score, match_summary = _score_chunk(chunk, queries)
        if score <= 0:
            continue
        scored.append((score, len(chunk.get("text", "")), chunk, match_summary))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)

    budgets = _source_budgets(max(1, top_k))
    selected: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    per_source_count: dict[str, int] = defaultdict(int)
    candidate_count = len(candidate_ids)
    total_chunks = len(chunks)
    query_count = len(queries)

    for score, _, chunk, match_summary in _required_exact_error_hits(scored, structured_errors):
        key = (str(chunk.get("source")), str(chunk.get("text")))
        if key in seen:
            continue
        seen.add(key)
        per_source_count[str(chunk.get("source_type", ""))] += 1
        selected.append(
            _selected_chunk_payload(
                score=score,
                chunk=chunk,
                match_summary=match_summary,
                candidate_count=candidate_count,
                total_chunks=total_chunks,
                query_count=query_count,
            )
        )

    for score, _, chunk, match_summary in scored:
        key = (str(chunk.get("source")), str(chunk.get("text")))
        if key in seen:
            continue
        source_type = str(chunk.get("source_type", ""))
        source_budget = budgets.get(source_type)
        if source_budget is not None and per_source_count[source_type] >= source_budget:
            continue
        seen.add(key)
        per_source_count[source_type] += 1
        selected.append(
            _selected_chunk_payload(
                score=score,
                chunk=chunk,
                match_summary=match_summary,
                candidate_count=candidate_count,
                total_chunks=total_chunks,
                query_count=query_count,
            )
        )
        if len(selected) >= max(1, top_k):
            return selected

    for score, _, chunk, match_summary in scored:
        key = (str(chunk.get("source")), str(chunk.get("text")))
        if key in seen:
            continue
        seen.add(key)
        selected.append(
            _selected_chunk_payload(
                score=score,
                chunk=chunk,
                match_summary=match_summary,
                candidate_count=candidate_count,
                total_chunks=total_chunks,
                query_count=query_count,
            )
        )
        if len(selected) >= max(1, top_k):
            break
    return selected
