from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.repositories.runtime_store import (
    RuntimeStoreError,
    backup_runtime_store,
    inspect_runtime_store,
    is_email_processed,
    load_rows,
    save_rows,
    update_email_processed,
    update_order_status,
    upsert_email_row,
    upsert_order_row,
)


def test_upsert_email_row_and_mark_processed(tmp_path: Path) -> None:
    store = tmp_path / "emails.db"
    upsert_email_row(store, {"message_id": "m1", "subject": "s1", "is_processed": False})
    update_email_processed(store, "m1", True, related_order_no="Q1")

    rows = load_rows(store)
    assert len(rows) == 1
    assert rows[0]["related_order_no"] == "Q1"
    assert is_email_processed(store, "m1") is True


def test_upsert_order_row_and_update_status(tmp_path: Path) -> None:
    store = tmp_path / "orders.db"
    upsert_order_row(
        store,
        "Q1",
        "100.00",
        "a@example.com",
        "m1",
        "NEW",
        eta_days=5,
        customer_unit="测试单位",
        customer_name="张三",
        quote_snapshot_path="/tmp/quote_snapshot.png",
        last_sender_email="sender@example.com",
    )
    update_order_status(store, "Q1", "MES已确定")

    rows = load_rows(store)
    assert len(rows) == 1
    assert rows[0]["status"] == "MES已确定"
    assert rows[0]["eta_days"] == 5
    assert rows[0]["customer_unit"] == "测试单位"
    assert rows[0]["customer_name"] == "张三"
    assert rows[0]["quote_snapshot_path"] == "/tmp/quote_snapshot.png"
    assert rows[0]["last_sender_email"] == "sender@example.com"


def test_load_rows_returns_empty_for_missing_store(tmp_path: Path) -> None:
    assert load_rows(tmp_path / "emails.db") == []


def test_load_rows_raises_on_corrupted_sqlite_payload_json(tmp_path: Path) -> None:
    store = tmp_path / "emails.db"
    upsert_email_row(store, {"message_id": "m1", "subject": "s1", "is_processed": False})
    with sqlite3.connect(store) as connection:
        connection.execute("UPDATE emails SET payload_json = ? WHERE message_id = ?", ("{broken", "m1"))

    with pytest.raises(RuntimeStoreError, match="payload_json"):
        load_rows(store)


def test_runtime_store_rejects_json_suffix(tmp_path: Path) -> None:
    with pytest.raises(RuntimeStoreError, match="必须使用 .db 路径"):
        upsert_email_row(tmp_path / "emails.json", {"message_id": "m1"})


def test_save_rows_replaces_sqlite_contents(tmp_path: Path) -> None:
    store = tmp_path / "orders.db"
    save_rows(store, [{"order_no": "Q1", "status": "NEW"}])
    save_rows(store, [{"order_no": "Q2", "status": "MES已确定"}])

    rows = load_rows(store)
    assert [row["order_no"] for row in rows] == ["Q2"]


def test_inspect_runtime_store_reports_sqlite_health(tmp_path: Path) -> None:
    store = tmp_path / "emails.db"
    upsert_email_row(
        store,
        {
            "message_id": "m1",
            "subject": "s1",
            "is_processed": True,
            "updated_at": "2026-04-15 09:00:00",
        },
    )

    result = inspect_runtime_store(store)

    assert result["backend"] == "sqlite"
    assert result["db_exists"] is True
    assert result["row_count"] == 1
    assert result["integrity_check"] == "ok"
    assert result["latest_updated_at"] == "2026-04-15 09:00:00"


def test_inspect_runtime_store_reports_missing_store(tmp_path: Path) -> None:
    result = inspect_runtime_store(tmp_path / "orders.db")

    assert result["backend"] == "missing"
    assert result["db_exists"] is False
    assert result["row_count"] == 0


def test_backup_runtime_store_creates_sqlite_backup(tmp_path: Path) -> None:
    store = tmp_path / "orders.db"
    upsert_order_row(store, "Q1", "100.00", "a@example.com", "m1", "NEW")

    backup_path = tmp_path / "backups" / "orders_backup.db"
    result = backup_runtime_store(store, backup_path)

    assert result["backup_path"] == str(backup_path)
    assert backup_path.exists()
    with sqlite3.connect(backup_path) as connection:
        row = connection.execute("SELECT COUNT(*) FROM orders").fetchone()
    assert row[0] == 1


def test_backup_runtime_store_rejects_missing_source(tmp_path: Path) -> None:
    with pytest.raises(RuntimeStoreError, match="不存在"):
        backup_runtime_store(tmp_path / "emails.db", tmp_path / "backups" / "emails_backup.db")
