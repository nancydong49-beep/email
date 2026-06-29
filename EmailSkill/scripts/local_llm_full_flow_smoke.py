#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.domain.models.autofix import StructuredError
from app.services.customer_revision_service import (
    apply_customer_patches_to_excel,
    handle_customer_revision_loop,
    patch_payloads_to_patches,
)
from app.services.excel_review_service import run_excel_review_pipeline
from app.services.intent_classifier import llm_intent_decision


LOCAL_API_URL = "http://127.0.0.1:8000/v1/chat/completions"
LOCAL_MODEL = "Qwen3.5-35B-A3B"
LOCAL_API_KEY = "EMPTY"


def ensure_local_llm_env() -> None:
    for prefix in ("MES_FIX", "INTENT", "CUSTOMER_REVISION"):
        os.environ[f"{prefix}_LLM_API_URL"] = LOCAL_API_URL
        os.environ[f"{prefix}_LLM_MODEL"] = LOCAL_MODEL
        os.environ[f"{prefix}_LLM_API_KEY"] = LOCAL_API_KEY


def health_check() -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open("http://127.0.0.1:8000/health", timeout=10) as response:
        body = response.read().decode("utf-8", errors="replace").strip()
    if body != "200" and body.lower() not in {"ok", ""}:
        # vLLM /health may return an empty body with HTTP 200.
        return


def find_header_column(worksheet: Any, header_name: str) -> tuple[int, int]:
    for row in range(1, min(worksheet.max_row, 40) + 1):
        for col in range(1, min(worksheet.max_column, 80) + 1):
            if worksheet.cell(row, col).value == header_name:
                return row, col
    raise RuntimeError(f"未找到列头: {header_name}")


def read_cell_value(excel_path: Path, row_number: int, column_name: str) -> Any:
    workbook = load_workbook(excel_path)
    worksheet = workbook[workbook.sheetnames[0]]
    _, column_index = find_header_column(worksheet, column_name)
    return worksheet.cell(row_number, column_index).value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run an offline EmailSkill full-flow smoke test with local vLLM.")
    parser.add_argument("--excel", required=True, help="Excel file used in the smoke test.")
    parser.add_argument("--revision", required=True, help="Customer revision email body.")
    parser.add_argument(
        "--intent-subject",
        default="ddPCR甲基化率检测下单",
        help="Sample initial order email subject for intent classification.",
    )
    parser.add_argument(
        "--intent-body",
        default="附件是 ddPCR 甲基化率检测订购单，请安排下单并尽快处理。",
        help="Sample initial order email body for intent classification.",
    )
    parser.add_argument(
        "--output-dir",
        default=str(PROJECT_ROOT / "data" / "output" / "local_llm_full_flow"),
        help="Directory used to store smoke-test artifacts.",
    )
    parser.add_argument("--target-row", type=int, default=13)
    parser.add_argument("--target-column", default="每管OD值")
    parser.add_argument(
        "--post-review",
        action="store_true",
        help="After applying the customer revision, run Excel review again. Disabled by default to match the live customer-revision flow.",
    )
    return parser.parse_args()


def main() -> int:
    args = build_parser()
    ensure_local_llm_env()
    health_check()

    excel_path = Path(args.excel).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    if not excel_path.exists():
        raise RuntimeError(f"Excel 文件不存在: {excel_path}")

    original_value = read_cell_value(excel_path, args.target_row, args.target_column)

    intent_started = time.perf_counter()
    intent_result = llm_intent_decision(args.intent_subject, args.intent_body)
    intent_elapsed = time.perf_counter() - intent_started

    revision_started = time.perf_counter()
    revision_result = handle_customer_revision_loop(
        {"body_text": args.revision},
        {"attachment_path": str(excel_path), "status": "awaiting_customer_revision"},
    )
    revision_elapsed = time.perf_counter() - revision_started

    patches = patch_payloads_to_patches(revision_result.get("patches"))
    revised_excel = output_dir / f"{excel_path.stem}_customer_revision.xlsx"

    apply_started = time.perf_counter()
    apply_result = apply_customer_patches_to_excel(excel_path, patches, revised_excel)
    apply_elapsed = time.perf_counter() - apply_started

    revised_value = read_cell_value(revised_excel, args.target_row, args.target_column)

    review_result = None
    review_elapsed = 0.0
    if args.post_review:
        review_started = time.perf_counter()
        review_result = run_excel_review_pipeline(
            excel_path=revised_excel,
            output_dir=output_dir / "review",
            auto_apply=False,
            allowed_fields=[args.target_column],
            structured_errors=[
                StructuredError(
                    row_number=args.target_row,
                    column_name=args.target_column,
                    error_type="post_revision_check",
                    raw_message=(
                        f"客户要求将第{args.target_row}行的{args.target_column}改为2，"
                        "请检查修订后的值是否正确且无需继续修复。"
                    ),
                )
            ],
        )
        review_elapsed = time.perf_counter() - review_started

    summary = {
        "local_llm": {
            "api_url": LOCAL_API_URL,
            "model": LOCAL_MODEL,
            "api_key": LOCAL_API_KEY,
        },
        "inputs": {
            "excel": str(excel_path),
            "revision": args.revision,
            "intent_subject": args.intent_subject,
            "intent_body": args.intent_body,
            "target_row": args.target_row,
            "target_column": args.target_column,
            "post_review": args.post_review,
        },
        "timings_s": {
            "intent_classification": round(intent_elapsed, 3),
            "revision_extraction": round(revision_elapsed, 3),
            "excel_patch_apply": round(apply_elapsed, 3),
            "post_revision_review": round(review_elapsed, 3),
            "end_to_end": round(intent_elapsed + revision_elapsed + apply_elapsed + review_elapsed, 3),
        },
        "intent_result": intent_result,
        "revision_result": revision_result,
        "patches": [patch.to_dict() for patch in patches],
        "excel_verification": {
            "original_value": original_value,
            "revised_value": revised_value,
            "revised_excel": str(revised_excel),
            "applied_changes": apply_result["applied_changes"],
        },
        "review_result": review_result,
    }

    summary_file = output_dir / "local_llm_full_flow_summary.json"
    summary_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
