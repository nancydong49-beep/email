#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.paths import DEFAULT_OUTPUT_ROOT
from app.services.mes_order_import_service import MesImportOptions, MesOrderImportService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MES 单条模板导入")
    parser.add_argument("--excel", required=True, help="待导入的 Excel 文件路径")
    parser.add_argument("--web-url", default=os.getenv("DY_WEB_URL", ""))
    parser.add_argument("--web-user", default=os.getenv("DY_WEB_USER"))
    parser.add_argument("--web-password", default=os.getenv("DY_WEB_PASSWORD"))
    parser.add_argument("--show-browser", action="store_true", help="已废弃，保留参数兼容性")
    parser.add_argument(
        "--generate-quote-sheet",
        action="store_true",
        help="导入成功后通过 API 创建报价单",
    )
    parser.add_argument(
        "--export-quote-xlsx",
        action="store_true",
        help="导入成功后通过 API 执行报价单创建、价格计算，并导出中文版报价单 Excel",
    )
    parser.add_argument(
        "--export-dir",
        default=str(DEFAULT_OUTPUT_ROOT),
        help="报价单导出目录",
    )
    parser.add_argument(
        "--retry-with-autofix",
        action="store_true",
        help="导入失败且拿到 MES 结构化报错后，执行一次 LLM + RAG 修复，并返回客户确认所需附件而不直接继续导入",
    )
    return parser


def emit(payload: dict, exit_code: int) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return exit_code


def main() -> int:
    args = build_parser().parse_args()
    excel_path = Path(args.excel).expanduser().resolve()
    export_dir = Path(args.export_dir).expanduser().resolve()
    export_dir.mkdir(parents=True, exist_ok=True)

    if not excel_path.exists():
        return emit(
            {
                "ok": False,
                "excel": str(excel_path),
                "error": "Excel 文件不存在",
                "used_autofix": False,
            },
            1,
        )
    if not args.web_url or not args.web_user or not args.web_password:
        return emit(
            {
                "ok": False,
                "excel": str(excel_path),
                "error": "缺少 MES 连接参数，请提供 --web-url --web-user --web-password 或对应环境变量",
                "used_autofix": False,
            },
            1,
        )

    service = MesOrderImportService()
    result = service.run(
        MesImportOptions(
            excel_path=excel_path,
            web_url=args.web_url,
            web_user=args.web_user,
            web_password=args.web_password,
            show_browser=args.show_browser,
            generate_quote_sheet=args.generate_quote_sheet,
            export_quote_xlsx=args.export_quote_xlsx,
            export_dir=export_dir,
            retry_with_autofix=args.retry_with_autofix,
        )
    )
    return emit(result, 0 if result.get("ok") or result.get("customer_review_required") else 1)


if __name__ == "__main__":
    sys.exit(main())
