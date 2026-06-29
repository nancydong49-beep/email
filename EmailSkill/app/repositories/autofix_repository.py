from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from app.domain.models.autofix import StructuredError
from app.utils.serialization import to_jsonable

'''
这个模块负责处理自动修复相关的数据存储和记录功能，包括：
1. 将自动修复的历史记录追加到一个日志文件中，记录每次修复的详细信息
2. 提供一个函数，用于将手动需要审核的错误记录写入一个 JSON 文件中
'''

def append_historical_fixes(
    *,
    history_file: Path,
    source_file: Path,
    attempt: int,
    applied: list[dict[str, Any]],
) -> None:
    if not applied:
        return
    # 创建历史文件的父目录，确保文件能够正确保存，即使目录不存在也能自动创建。

# 
    history_file.parent.mkdir(parents=True, exist_ok=True)
    # 为每个修复记录创建详细的记录字典
    with history_file.open("a", encoding="utf-8") as handle:
        for change in applied:
            record = {
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "attempt": attempt,
                "input_file": str(source_file),
                "row_number": change.get("row_number"),
                "column_name": change.get("column_name"),
                "old_value": to_jsonable(change.get("old_value")),
                "new_value": to_jsonable(change.get("new_value")),
                "reason": change.get("reason"),
                "confidence": change.get("confidence", 0.0),
            }
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

## 写入手动需要审核的错误记录到 JSON 文件
def write_manual_todo(
    *,
    output_dir: Path,
    reason: str,
    issues: list[StructuredError],
    attempts: list[dict[str, Any]],
) -> Path:
    todo_file = output_dir / "mes_manual_review_todo.json"
    todo_file.write_text(
        json.dumps(
            {
                "status": "manual_review_required",
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ## 需要手动修复的原因
                "reason": reason,
                "issues": [issue.to_dict() for issue in issues],
                "attempts": attempts,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return todo_file
