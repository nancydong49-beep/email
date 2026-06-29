#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.paths import DEFAULT_RAG_DIR
from app.core.settings import ExcelAutofixSettings
from app.domain.models.autofix import StructuredError
from app.services.excel_autofix_service import run_excel_autofix_pipeline


def parse_args() -> argparse.Namespace:
    settings = ExcelAutofixSettings()
    parser = argparse.ArgumentParser(description="RAG+LLM Excel 自动修复 Skill")
    parser.add_argument("--excel", required=True, help="待修复 Excel 路径")
    parser.add_argument("--output-dir", default=str(settings.output_root), help="输出根目录")
    parser.add_argument("--rag-corpus-dir", default=str(DEFAULT_RAG_DIR), help="RAG 知识库目录")
    parser.add_argument("--allowed-fields-json", default="", help="允许修改字段白名单 JSON 文件(数组)")
    parser.add_argument("--structured-errors-json", default="", help="MES 返回的结构化报错 JSON 文件")
    parser.add_argument("--max-retries", type=int, default=settings.max_retries, help="最大重试次数")
    parser.add_argument("--min-llm-confidence", type=float, default=settings.min_llm_confidence, help="LLM 最小置信度")
    parser.add_argument("--rag-top-k", type=int, default=settings.rag_top_k, help="RAG 召回片段数")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    excel_path = Path(args.excel).expanduser().resolve()
    if not excel_path.exists():
        raise RuntimeError(f"Excel不存在: {excel_path}")

    allowed_fields: list[str] | None = None
    if args.allowed_fields_json:
        whitelist_path = Path(args.allowed_fields_json).expanduser().resolve()
        raw = json.loads(whitelist_path.read_text(encoding="utf-8")) if whitelist_path.exists() else []
        if isinstance(raw, list):
            allowed_fields = [str(item) for item in raw]

    structured_errors: list[StructuredError] | None = None
    if args.structured_errors_json:
        error_path = Path(args.structured_errors_json).expanduser().resolve()
        raw_errors = json.loads(error_path.read_text(encoding="utf-8")) if error_path.exists() else []
        if isinstance(raw_errors, list):
            structured_errors = []
            for item in raw_errors:
                if not isinstance(item, dict):
                    continue
                structured_errors.append(
                    StructuredError(
                        row_number=item.get("row_number") if isinstance(item.get("row_number"), int) else None,
                        column_name=str(item.get("column_name", "")).strip() or None,
                        error_type=str(item.get("error_type", "mes_validation")).strip() or "mes_validation",
                        raw_message=str(item.get("raw_message", "")).strip(),
                    )
                )

    result = run_excel_autofix_pipeline(
        excel_path=excel_path,
        output_dir=Path(args.output_dir).expanduser().resolve(),
        rag_corpus_dir=Path(args.rag_corpus_dir).expanduser().resolve(),
        allowed_fields=allowed_fields,
        structured_errors=structured_errors,
        max_retries=max(0, int(args.max_retries)),
        min_llm_confidence=float(args.min_llm_confidence),
        rag_top_k=max(1, int(args.rag_top_k)),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
