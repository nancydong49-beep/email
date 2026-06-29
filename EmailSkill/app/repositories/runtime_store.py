from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any


class RuntimeStoreError(RuntimeError):
    """Raised when runtime state cannot be read or written safely."""


EMAIL_KNOWN_KEYS = {
    "message_id",
    "from_email",
    "subject",
    "body_content",
    "quoted_history",
    "attachments",
    "cc",
    "in_reply_to",
    "references",
    "related_order_no",
    "is_processed",
    "updated_at",
}

ORDER_KNOWN_KEYS = {
    "order_no",
    "price",
    "customer_email",
    "source_message_id",
    "status",
    "eta_days",
    "customer_unit",
    "customer_name",
    "created_at",
    "updated_at",
}


def _resolved_db_path(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if resolved.suffix == ".db":
        return resolved
    if resolved.suffix == "":
        return resolved.with_suffix(".db")
    raise RuntimeStoreError(f"运行态存储必须使用 .db 路径: {path}")


def _store_kind(path: Path) -> str:
    stem = _resolved_db_path(path).stem.lower()
    if stem in {"emails", "orders"}:
        return stem
    raise RuntimeStoreError(f"不支持的运行态存储路径: {path}")


def _connect_store(path: Path, *, create: bool) -> sqlite3.Connection | None:
    db_path = _resolved_db_path(path)
    if not create and not db_path.exists():
        return None
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    _ensure_schema(connection, _store_kind(db_path))
    return connection


def _ensure_schema(connection: sqlite3.Connection, store_kind: str) -> None:
    if store_kind == "emails":
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS emails (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id TEXT NOT NULL UNIQUE,
                from_email TEXT,
                subject TEXT,
                body_content TEXT,
                quoted_history TEXT,
                attachments_json TEXT NOT NULL DEFAULT '[]',
                cc_json TEXT NOT NULL DEFAULT '[]',
                in_reply_to TEXT,
                references_text TEXT,
                related_order_no TEXT,
                is_processed INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT,
                payload_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS idx_emails_is_processed ON emails(is_processed);
            """
        )
    elif store_kind == "orders":
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS orders (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                order_no TEXT NOT NULL UNIQUE,
                price TEXT,
                customer_email TEXT,
                source_message_id TEXT,
                status TEXT,
                eta_days INTEGER NOT NULL DEFAULT 0,
                customer_unit TEXT,
                customer_name TEXT,
                created_at TEXT,
                updated_at TEXT,
                payload_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
            """
        )
    else:
        raise RuntimeStoreError(f"未知运行态存储类型: {store_kind}")
    connection.commit()


def _validate_rows(data: object, *, path: Path) -> list[dict]:
    if not isinstance(data, list):
        raise RuntimeStoreError(f"运行态数据根节点必须是列表: {path}")
    invalid_indexes = [index for index, item in enumerate(data) if not isinstance(item, dict)]
    if invalid_indexes:
        preview = ", ".join(str(index) for index in invalid_indexes[:5])
        raise RuntimeStoreError(f"运行态数据列表元素必须是对象，非法索引: {preview} @ {path}")
    return list(data)


def _json_dumps(value: object, *, fallback: str) -> str:
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return fallback


def _decode_json_text(value: object, *, fallback: object, context: str) -> object:
    text = str(value or "").strip()
    if not text:
        return fallback
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeStoreError(f"运行态 SQLite JSON 字段解析失败: {context}: {exc}") from exc


def _email_row_to_record(row: dict) -> dict[str, Any]:
    payload = {key: value for key, value in row.items() if key not in EMAIL_KNOWN_KEYS}
    return {
        "message_id": str(row.get("message_id", "")).strip(),
        "from_email": row.get("from_email"),
        "subject": row.get("subject"),
        "body_content": row.get("body_content"),
        "quoted_history": row.get("quoted_history"),
        "attachments_json": _json_dumps(row.get("attachments", []), fallback="[]"),
        "cc_json": _json_dumps(row.get("cc", []), fallback="[]"),
        "in_reply_to": row.get("in_reply_to"),
        "references_text": row.get("references"),
        "related_order_no": row.get("related_order_no"),
        "is_processed": 1 if bool(row.get("is_processed", False)) else 0,
        "updated_at": row.get("updated_at"),
        "payload_json": _json_dumps(payload, fallback="{}"),
    }


def _email_record_to_row(record: sqlite3.Row) -> dict:
    message_id = str(record["message_id"] or "").strip()
    payload = _decode_json_text(
        record["payload_json"],
        fallback={},
        context=f"emails.payload_json message_id={message_id}",
    )
    row = payload if isinstance(payload, dict) else {}
    row.update(
        {
            "message_id": record["message_id"],
            "from_email": record["from_email"],
            "subject": record["subject"],
            "body_content": record["body_content"],
            "quoted_history": record["quoted_history"],
            "attachments": _decode_json_text(
                record["attachments_json"],
                fallback=[],
                context=f"emails.attachments_json message_id={message_id}",
            ),
            "cc": _decode_json_text(
                record["cc_json"],
                fallback=[],
                context=f"emails.cc_json message_id={message_id}",
            ),
            "in_reply_to": record["in_reply_to"],
            "references": record["references_text"],
            "related_order_no": record["related_order_no"],
            "is_processed": bool(record["is_processed"]),
            "updated_at": record["updated_at"],
        }
    )
    return row


def _order_row_to_record(row: dict) -> dict[str, Any]:
    payload = {key: value for key, value in row.items() if key not in ORDER_KNOWN_KEYS}
    eta_days_raw = row.get("eta_days", 0)
    try:
        eta_days = int(eta_days_raw or 0)
    except (TypeError, ValueError, OverflowError):
        eta_days = 0
    return {
        "order_no": str(row.get("order_no", "")).strip(),
        "price": row.get("price"),
        "customer_email": row.get("customer_email"),
        "source_message_id": row.get("source_message_id"),
        "status": row.get("status"),
        "eta_days": eta_days,
        "customer_unit": row.get("customer_unit"),
        "customer_name": row.get("customer_name"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "payload_json": _json_dumps(payload, fallback="{}"),
    }


def _order_record_to_row(record: sqlite3.Row) -> dict:
    order_no = str(record["order_no"] or "").strip()
    payload = _decode_json_text(
        record["payload_json"],
        fallback={},
        context=f"orders.payload_json order_no={order_no}",
    )
    row = payload if isinstance(payload, dict) else {}
    row.update(
        {
            "order_no": record["order_no"],
            "price": record["price"],
            "customer_email": record["customer_email"],
            "source_message_id": record["source_message_id"],
            "status": record["status"],
            "eta_days": int(record["eta_days"] or 0),
            "customer_unit": record["customer_unit"],
            "customer_name": record["customer_name"],
            "created_at": record["created_at"],
            "updated_at": record["updated_at"],
        }
    )
    return row


def _replace_rows(connection: sqlite3.Connection, store_kind: str, rows: list[dict]) -> None:
    if store_kind == "emails":
        connection.execute("DELETE FROM emails")
        for row in rows:
            record = _email_row_to_record(row)
            if not record["message_id"]:
                continue
            connection.execute(
                """
                INSERT INTO emails (
                    message_id, from_email, subject, body_content, quoted_history,
                    attachments_json, cc_json, in_reply_to, references_text,
                    related_order_no, is_processed, updated_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["message_id"],
                    record["from_email"],
                    record["subject"],
                    record["body_content"],
                    record["quoted_history"],
                    record["attachments_json"],
                    record["cc_json"],
                    record["in_reply_to"],
                    record["references_text"],
                    record["related_order_no"],
                    record["is_processed"],
                    record["updated_at"],
                    record["payload_json"],
                ),
            )
    elif store_kind == "orders":
        connection.execute("DELETE FROM orders")
        for row in rows:
            record = _order_row_to_record(row)
            if not record["order_no"]:
                continue
            connection.execute(
                """
                INSERT INTO orders (
                    order_no, price, customer_email, source_message_id, status,
                    eta_days, customer_unit, customer_name, created_at, updated_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["order_no"],
                    record["price"],
                    record["customer_email"],
                    record["source_message_id"],
                    record["status"],
                    record["eta_days"],
                    record["customer_unit"],
                    record["customer_name"],
                    record["created_at"],
                    record["updated_at"],
                    record["payload_json"],
                ),
            )
    else:
        raise RuntimeStoreError(f"未知运行态存储类型: {store_kind}")
    connection.commit()


def describe_runtime_store(path: Path) -> dict[str, str]:
    db_path = _resolved_db_path(path)
    return {
        "store_kind": _store_kind(db_path),
        "requested_path": str(db_path),
        "db_path": str(db_path),
    }


def inspect_runtime_store(path: Path) -> dict[str, Any]:
    info = describe_runtime_store(path)
    store_kind = info["store_kind"]
    db_path = Path(info["db_path"])
    wal_path = Path(str(db_path) + "-wal")
    shm_path = Path(str(db_path) + "-shm")
    result: dict[str, Any] = {
        **info,
        "backend": "missing",
        "exists": False,
        "db_exists": db_path.exists(),
        "row_count": 0,
        "integrity_check": None,
        "latest_updated_at": None,
        "active_file_size_bytes": db_path.stat().st_size if db_path.exists() else 0,
        "wal_size_bytes": wal_path.stat().st_size if wal_path.exists() else 0,
        "shm_size_bytes": shm_path.stat().st_size if shm_path.exists() else 0,
    }
    if not db_path.exists():
        return result

    result["backend"] = "sqlite"
    result["exists"] = True
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(db_path)
        row = connection.execute(
            f"SELECT COUNT(*) AS total, MAX(updated_at) AS latest_updated_at FROM {store_kind}"
        ).fetchone()
        integrity_rows = connection.execute("PRAGMA integrity_check").fetchall()
        result["row_count"] = int(row[0] or 0) if row else 0
        result["latest_updated_at"] = str(row[1]).strip() if row and row[1] else None
        integrity_values = [str(item[0]).strip().lower() for item in integrity_rows if item]
        result["integrity_check"] = "ok" if integrity_values == ["ok"] else ", ".join(integrity_values) or "unknown"
    except sqlite3.Error as exc:
        raise RuntimeStoreError(f"运行态 SQLite 健康检查失败: {db_path}: {exc}") from exc
    finally:
        if connection is not None:
            connection.close()
    return result


def backup_runtime_store(path: Path, backup_path: Path) -> dict[str, str | int]:
    store_info = describe_runtime_store(path)
    db_path = Path(store_info["db_path"])
    target_path = _resolved_db_path(backup_path)
    if not db_path.exists():
        raise RuntimeStoreError(f"运行态存储不存在，无法备份: {path}")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.exists():
        target_path.unlink()

    source_connection = sqlite3.connect(db_path)
    target_connection = sqlite3.connect(target_path)
    try:
        source_connection.backup(target_connection)
        target_connection.commit()
    except sqlite3.Error as exc:
        raise RuntimeStoreError(f"运行态 SQLite 备份失败: {db_path} -> {target_path}: {exc}") from exc
    finally:
        target_connection.close()
        source_connection.close()

    return {
        "store_kind": store_info["store_kind"],
        "requested_path": store_info["requested_path"],
        "db_path": str(db_path),
        "backup_path": str(target_path),
        "backup_size_bytes": target_path.stat().st_size,
    }


def load_rows(path: Path) -> list[dict]:
    connection = _connect_store(path, create=False)
    if connection is None:
        return []
    store_kind = _store_kind(path)
    try:
        rows = connection.execute(f"SELECT * FROM {store_kind} ORDER BY seq ASC").fetchall()
        if store_kind == "emails":
            return [_email_record_to_row(row) for row in rows]
        return [_order_record_to_row(row) for row in rows]
    except sqlite3.Error as exc:
        raise RuntimeStoreError(f"运行态 SQLite 读取失败: {_resolved_db_path(path)}: {exc}") from exc
    finally:
        connection.close()


def save_rows(path: Path, rows: list[dict]) -> None:
    payload = _validate_rows(rows, path=_resolved_db_path(path))
    connection = _connect_store(path, create=True)
    if connection is None:
        raise RuntimeStoreError(f"无法初始化运行态存储: {path}")
    try:
        _replace_rows(connection, _store_kind(path), payload)
    except sqlite3.Error as exc:
        raise RuntimeStoreError(f"运行态 SQLite 写入失败: {_resolved_db_path(path)}: {exc}") from exc
    finally:
        connection.close()


def upsert_email_row(path: Path, row: dict) -> None:
    record = _email_row_to_record(row)
    message_id = record["message_id"]
    if not message_id:
        return
    connection = _connect_store(path, create=True)
    if connection is None:
        raise RuntimeStoreError(f"无法初始化运行态存储: {path}")
    try:
        connection.execute(
            """
            INSERT INTO emails (
                message_id, from_email, subject, body_content, quoted_history,
                attachments_json, cc_json, in_reply_to, references_text,
                related_order_no, is_processed, updated_at, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                from_email=excluded.from_email,
                subject=excluded.subject,
                body_content=excluded.body_content,
                quoted_history=excluded.quoted_history,
                attachments_json=excluded.attachments_json,
                cc_json=excluded.cc_json,
                in_reply_to=excluded.in_reply_to,
                references_text=excluded.references_text,
                related_order_no=excluded.related_order_no,
                is_processed=excluded.is_processed,
                updated_at=excluded.updated_at,
                payload_json=excluded.payload_json
            """,
            (
                record["message_id"],
                record["from_email"],
                record["subject"],
                record["body_content"],
                record["quoted_history"],
                record["attachments_json"],
                record["cc_json"],
                record["in_reply_to"],
                record["references_text"],
                record["related_order_no"],
                record["is_processed"],
                record["updated_at"],
                record["payload_json"],
            ),
        )
        connection.commit()
    except sqlite3.Error as exc:
        raise RuntimeStoreError(f"邮件运行态写入失败: {_resolved_db_path(path)}: {exc}") from exc
    finally:
        connection.close()


def update_email_processed(path: Path, message_id: str, is_processed: bool, related_order_no: str = "") -> None:
    normalized_message_id = (message_id or "").strip()
    if not normalized_message_id:
        return
    now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    connection = _connect_store(path, create=True)
    if connection is None:
        raise RuntimeStoreError(f"无法初始化运行态存储: {path}")
    try:
        if related_order_no:
            connection.execute(
                """
                UPDATE emails
                SET is_processed = ?, related_order_no = ?, updated_at = ?
                WHERE message_id = ?
                """,
                (1 if is_processed else 0, related_order_no, now_text, normalized_message_id),
            )
        else:
            connection.execute(
                """
                UPDATE emails
                SET is_processed = ?, updated_at = ?
                WHERE message_id = ?
                """,
                (1 if is_processed else 0, now_text, normalized_message_id),
            )
        connection.commit()
    except sqlite3.Error as exc:
        raise RuntimeStoreError(f"邮件运行态更新失败: {_resolved_db_path(path)}: {exc}") from exc
    finally:
        connection.close()


def mark_email_moved_to_todo(
    path: Path,
    *,
    message_id: str,
    reason: str,
    todo_folder: str,
    related_order_no: str = "",
) -> None:
    normalized_message_id = (message_id or "").strip()
    if not normalized_message_id:
        return
    now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = load_rows(path)
    row = next(
        (dict(item) for item in rows if str(item.get("message_id", "")).strip() == normalized_message_id),
        {"message_id": normalized_message_id},
    )
    row.update(
        {
            "message_id": normalized_message_id,
            "is_processed": False,
            "moved_to_todo": True,
            "todo_reason": str(reason or "").strip() or "未记录原因",
            "todo_folder": str(todo_folder or "").strip(),
            "todo_moved_at": now_text,
            "updated_at": now_text,
        }
    )
    if related_order_no:
        row["related_order_no"] = related_order_no
    else:
        row.setdefault("related_order_no", "")
    row.setdefault("from_email", "")
    row.setdefault("subject", "")
    row.setdefault("body_content", "")
    row.setdefault("quoted_history", "")
    row.setdefault("attachments", [])
    row.setdefault("cc", [])
    row.setdefault("in_reply_to", "")
    row.setdefault("references", "")
    upsert_email_row(path, row)


def is_email_processed(path: Path, message_id: str) -> bool:
    normalized_message_id = (message_id or "").strip()
    if not normalized_message_id:
        return False
    connection = _connect_store(path, create=False)
    if connection is None:
        return False
    try:
        row = connection.execute(
            "SELECT is_processed FROM emails WHERE message_id = ?",
            (normalized_message_id,),
        ).fetchone()
        return bool(row["is_processed"]) if row else False
    except sqlite3.Error as exc:
        raise RuntimeStoreError(f"邮件运行态读取失败: {_resolved_db_path(path)}: {exc}") from exc
    finally:
        connection.close()


def upsert_order_row(
    path: Path,
    order_no: str,
    price: str,
    customer_email: str,
    source_message_id: str,
    status: str,
    eta_days: int | None = None,
    customer_unit: str | None = None,
    customer_name: str | None = None,
    salesperson_name: str | None = None,
    quote_snapshot_path: str | None = None,
    last_sent_subject: str | None = None,
    last_sent_at: str | None = None,
    last_sent_body_text: str | None = None,
    last_sent_body_html: str | None = None,
    last_sender_email: str | None = None,
) -> None:
    now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    record = _order_row_to_record(
        {
            "order_no": order_no,
            "price": price,
            "customer_email": customer_email,
            "source_message_id": source_message_id,
            "status": status,
            "eta_days": int(eta_days) if eta_days is not None else 0,
            "customer_unit": str(customer_unit or "").strip(),
            "customer_name": str(customer_name or "").strip(),
            "salesperson_name": str(salesperson_name or "").strip(),
            "quote_snapshot_path": str(quote_snapshot_path or "").strip(),
            "last_sent_subject": str(last_sent_subject or "").strip(),
            "last_sent_at": str(last_sent_at or "").strip(),
            "last_sent_body_text": str(last_sent_body_text or "").strip(),
            "last_sent_body_html": str(last_sent_body_html or "").strip(),
            "last_sender_email": str(last_sender_email or "").strip(),
            "created_at": now_text,
            "updated_at": now_text,
        }
    )
    normalized_order_no = record["order_no"]
    if not normalized_order_no:
        return
    connection = _connect_store(path, create=True)
    if connection is None:
        raise RuntimeStoreError(f"无法初始化运行态存储: {path}")
    try:
        existing = connection.execute(
            "SELECT created_at FROM orders WHERE order_no = ?",
            (normalized_order_no,),
        ).fetchone()
        created_at = existing["created_at"] if existing else record["created_at"]
        connection.execute(
            """
            INSERT INTO orders (
                order_no, price, customer_email, source_message_id, status,
                eta_days, customer_unit, customer_name, created_at, updated_at, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(order_no) DO UPDATE SET
                price=excluded.price,
                customer_email=excluded.customer_email,
                source_message_id=excluded.source_message_id,
                status=excluded.status,
                eta_days=excluded.eta_days,
                customer_unit=excluded.customer_unit,
                customer_name=excluded.customer_name,
                updated_at=excluded.updated_at,
                payload_json=excluded.payload_json
            """,
            (
                normalized_order_no,
                record["price"],
                record["customer_email"],
                record["source_message_id"],
                record["status"],
                record["eta_days"],
                record["customer_unit"],
                record["customer_name"],
                created_at,
                record["updated_at"],
                record["payload_json"],
            ),
        )
        connection.commit()
    except sqlite3.Error as exc:
        raise RuntimeStoreError(f"订单运行态写入失败: {_resolved_db_path(path)}: {exc}") from exc
    finally:
        connection.close()


def update_order_status(path: Path, order_no: str, status: str) -> None:
    normalized_order_no = (order_no or "").strip()
    if not normalized_order_no:
        return
    now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    connection = _connect_store(path, create=True)
    if connection is None:
        raise RuntimeStoreError(f"无法初始化运行态存储: {path}")
    try:
        connection.execute(
            """
            UPDATE orders
            SET status = ?, updated_at = ?
            WHERE order_no = ?
            """,
            (status, now_text, normalized_order_no),
        )
        connection.commit()
    except sqlite3.Error as exc:
        raise RuntimeStoreError(f"订单运行态更新失败: {_resolved_db_path(path)}: {exc}") from exc
    finally:
        connection.close()
