from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from app.core.paths import DEFAULT_RAG_DIR


DEFAULT_REVIEW_RULEBOOK = DEFAULT_RAG_DIR / "excel_review_rules.template.yaml"
DEFAULT_MARKDOWN_RULE_SOURCE = DEFAULT_RAG_DIR / "mes_import_rules.md"


def _default_review_rulebook() -> dict[str, Any]:
    markdown_path = DEFAULT_MARKDOWN_RULE_SOURCE.resolve()
    return {
        "version": 1,
        "pipeline": {
            "grouping": {
                "key_columns": [],
                "small_group_max_rows": 5,
                "large_group": {
                    "window_size": 5,
                    "overlap": 2,
                },
            },
            "review": {
                "auto_apply_confidence_threshold": 0.8,
                "manual_review_on_global_blockers": True,
            },
            "rag_ingestion": {
                "embedding_columns": [],
                "metadata_columns": [],
                "excluded_columns": [],
                "sensitive_columns": {},
            },
            "markdown_rule_source": str(markdown_path),
        },
        "column_rules": [],
        "row_rules": [],
        "cross_row_rules": [],
        "global_rules": [],
        "rule_source": "default",
        "rule_source_path": None,
        "markdown_rule_source_path": str(markdown_path),
    }


def load_review_rulebook(rulebook_path: Path | None = None) -> dict[str, Any]:
    if rulebook_path is None:
        return _default_review_rulebook()

    path = rulebook_path.expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"未找到送审规则库: {path}")

    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict):
        raise RuntimeError("送审规则库必须是 YAML 映射对象")

    payload.setdefault("version", 1)
    payload.setdefault("pipeline", {})
    payload.setdefault("column_rules", [])
    payload.setdefault("row_rules", [])
    payload.setdefault("cross_row_rules", [])
    payload.setdefault("global_rules", [])

    pipeline = payload["pipeline"]
    if not isinstance(pipeline, dict):
        raise RuntimeError("pipeline 配置必须是对象")

    grouping = pipeline.setdefault("grouping", {})
    grouping.setdefault("key_columns", [])
    grouping.setdefault("small_group_max_rows", 5)
    grouping.setdefault("large_group", {})
    grouping["large_group"].setdefault("window_size", 5)
    grouping["large_group"].setdefault("overlap", 2)

    review = pipeline.setdefault("review", {})
    review.setdefault("auto_apply_confidence_threshold", 0.8)
    review.setdefault("manual_review_on_global_blockers", True)

    ingestion = pipeline.setdefault("rag_ingestion", {})
    ingestion.setdefault("embedding_columns", [])
    ingestion.setdefault("metadata_columns", [])
    ingestion.setdefault("excluded_columns", [])
    ingestion.setdefault("sensitive_columns", {})

    markdown_rule_source = pipeline.get("markdown_rule_source") or str(DEFAULT_MARKDOWN_RULE_SOURCE)
    markdown_path = Path(str(markdown_rule_source)).expanduser()
    if not markdown_path.is_absolute():
        markdown_path = (path.parent / markdown_path).resolve()
    else:
        markdown_path = markdown_path.resolve()

    for key in ("column_rules", "row_rules", "cross_row_rules", "global_rules"):
        value = payload.get(key)
        if value is None:
            payload[key] = []
            continue
        if not isinstance(value, list):
            raise RuntimeError(f"{key} 配置必须是数组")
    payload["rule_source"] = "yaml"
    payload["rule_source_path"] = str(path)
    payload["markdown_rule_source_path"] = str(markdown_path)

    return payload
