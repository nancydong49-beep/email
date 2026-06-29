#!/usr/bin/env python3
"""
Skill: 邮件附件 -> MES导入 -> 报价导出 -> Excel清洗 -> 邮件回复
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.cli.email_order_cli import main


if __name__ == "__main__":
    raise SystemExit(main())
