#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.paths import DEFAULT_GUEST_MESSAGE_PATH, DEFAULT_SALES_LIST_PATH
from app.utils.runtime_templates import ensure_runtime_reference_templates


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="初始化 EmailSkill 运行态主数据模板")
    parser.add_argument(
        "--guest-message-path",
        default=str(DEFAULT_GUEST_MESSAGE_PATH),
        help="guest_message.xlsx 输出路径",
    )
    parser.add_argument(
        "--sales-list-path",
        default=str(DEFAULT_SALES_LIST_PATH),
        help="SalesList.xlsx 输出路径",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="已存在时覆盖目标模板",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    result = ensure_runtime_reference_templates(
        guest_message_path=Path(args.guest_message_path),
        sales_list_path=Path(args.sales_list_path),
        overwrite=args.force,
    )
    payload = {
        "status": "ok",
        "guest_message_path": str(Path(args.guest_message_path).expanduser().resolve()),
        "sales_list_path": str(Path(args.sales_list_path).expanduser().resolve()),
        **result,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
