#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Sequence


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.paths import DEFAULT_EMAILS_DB_PATH, DEFAULT_ORDERS_DB_PATH, DEFAULT_RUNTIME_DIR
from app.repositories.runtime_store import backup_runtime_store, inspect_runtime_store, load_rows


def _default_store_paths() -> list[Path]:
    return [DEFAULT_EMAILS_DB_PATH, DEFAULT_ORDERS_DB_PATH]


def _resolved_store_paths(raw_paths: Sequence[str] | None) -> list[Path]:
    if not raw_paths:
        return [path.expanduser().resolve() for path in _default_store_paths()]
    return [Path(path).expanduser().resolve() for path in raw_paths]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="管理 EmailSkill 运行态 SQLite 存储")
    subparsers = parser.add_subparsers(dest="command", required=True)

    status_parser = subparsers.add_parser("status", help="查看运行态存储状态与健康信息")
    status_parser.add_argument(
        "--store-path",
        action="append",
        dest="store_paths",
        help="SQLite .db 存储路径，可重复传入；默认同时检查 emails.db 和 orders.db",
    )

    backup_parser = subparsers.add_parser("backup", help="备份运行态 SQLite 文件")
    backup_parser.add_argument(
        "--store-path",
        action="append",
        dest="store_paths",
        help="SQLite .db 存储路径，可重复传入；默认同时备份 emails.db 和 orders.db",
    )
    backup_parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_RUNTIME_DIR / "backups"),
        help="备份输出目录，默认 data/runtime/backups",
    )

    export_parser = subparsers.add_parser("export-json", help="导出当前运行态数据为 JSON 快照")
    export_parser.add_argument(
        "--store-path",
        action="append",
        dest="store_paths",
        help="SQLite .db 存储路径，可重复传入；默认同时导出 emails.db 和 orders.db",
    )
    export_parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_RUNTIME_DIR / "exports"),
        help="JSON 导出目录，默认 data/runtime/exports",
    )

    return parser


def _build_backup_path(store_path: Path, output_dir: Path) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return output_dir / f"{store_path.stem}_{timestamp}.db"


def command_status(store_paths: list[Path]) -> dict:
    return {
        "status": "ok",
        "stores": [inspect_runtime_store(path) for path in store_paths],
    }


def command_backup(store_paths: list[Path], output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    backups = []
    for path in store_paths:
        backups.append(backup_runtime_store(path, _build_backup_path(path, output_dir)))
    return {
        "status": "ok",
        "output_dir": str(output_dir),
        "backups": backups,
    }


def command_export_json(store_paths: list[Path], output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    exports = []
    for path in store_paths:
        rows = load_rows(path)
        output_path = output_dir / f"{path.stem}.json"
        output_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        exports.append(
            {
                "requested_path": str(path),
                "output_path": str(output_path),
                "row_count": len(rows),
                "size_bytes": output_path.stat().st_size,
            }
        )
    return {
        "status": "ok",
        "output_dir": str(output_dir),
        "exports": exports,
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    store_paths = _resolved_store_paths(getattr(args, "store_paths", None))

    if args.command == "status":
        payload = command_status(store_paths)
    elif args.command == "backup":
        payload = command_backup(store_paths, Path(args.output_dir).expanduser().resolve())
    elif args.command == "export-json":
        payload = command_export_json(store_paths, Path(args.output_dir).expanduser().resolve())
    else:
        raise RuntimeError(f"不支持的命令: {args.command}")

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
