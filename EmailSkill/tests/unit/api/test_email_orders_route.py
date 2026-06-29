from __future__ import annotations

import os
from pathlib import Path

import pytest


pytest.importorskip("fastapi")
from fastapi import HTTPException

from app.api.routes.email_orders import get_email_order_logs, get_email_order_status, run_email_order
from app.schemas.email_orders import EmailOrderRequest


def _allow_tmp_api_paths(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("app.api.path_guard.allowed_api_roots", lambda: (tmp_path.resolve(),))


def _set_runtime_env(monkeypatch) -> None:
    monkeypatch.setenv("ALIYUN_EMAIL", "a@example.com")
    monkeypatch.setenv("ALIYUN_EMAIL_PASSWORD", "secret")
    monkeypatch.setenv("DY_WEB_URL", "http://example.com")
    monkeypatch.setenv("DY_WEB_USER", "u")
    monkeypatch.setenv("DY_WEB_PASSWORD", "p")


def test_email_orders_route_invokes_service(monkeypatch, tmp_path: Path) -> None:
    def fake_run(self, options):
        return {"status": "ok", "processed_new_orders": 1, "confirmed_orders": 0}

    monkeypatch.setattr("app.api.routes.email_orders.EmailOrderService.run", fake_run)
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    _set_runtime_env(monkeypatch)

    result = run_email_order(
        EmailOrderRequest(
            folder="INBOX",
            todo_folder="TODO",
            attachment_filter_primer_order_only=True,
            download_dir=str(tmp_path / "download"),
            export_dir=str(tmp_path / "export"),
            guest_message_path=str(tmp_path / "guest.xlsx"),
            sales_list_path=str(tmp_path / "sales.xlsx"),
            emails_store_path=str(tmp_path / "emails.db"),
            orders_store_path=str(tmp_path / "orders.db"),
            mail_auth_state_path=str(tmp_path / "mail_auth_state.json"),
            rag_corpus_dir=str(tmp_path / "rag"),
        )
    )

    assert result["status"] == "ok"


def test_email_orders_status_route_returns_runtime_snapshot(monkeypatch) -> None:
    def fake_status(self, **kwargs):
        return {
            "status": "ok",
            "emails": {"total": 3, "processed": 2, "unprocessed": 1},
            "orders": {"total": 2, "by_status": {"已下单": 1}},
            "attachment_reviews": {"total": 1, "active": 1, "by_status": {"awaiting_customer_revision": 1}},
        }

    monkeypatch.setattr("app.api.routes.email_orders.EmailOrderService.runtime_status", fake_status)
    result = get_email_order_status()

    assert result["emails"]["unprocessed"] == 1


def test_email_orders_route_requires_server_side_credentials(monkeypatch, tmp_path: Path) -> None:
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    monkeypatch.delenv("ALIYUN_EMAIL", raising=False)
    monkeypatch.setenv("ALIYUN_EMAIL_PASSWORD", "secret")
    monkeypatch.setenv("DY_WEB_URL", "http://example.com")
    monkeypatch.setenv("DY_WEB_USER", "u")
    monkeypatch.setenv("DY_WEB_PASSWORD", "p")

    with pytest.raises(HTTPException) as exc_info:
        run_email_order(EmailOrderRequest())

    assert exc_info.value.status_code == 500
    assert "ALIYUN_EMAIL" in exc_info.value.detail


def test_email_orders_logs_route_returns_tail(monkeypatch, tmp_path: Path) -> None:
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    log_file = tmp_path / "email_order_daemon.log"
    log_file.write_text("line1\nline2\nline3\n", encoding="utf-8")
    pid_file = tmp_path / "email_order_daemon.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    result = get_email_order_logs(log_file=str(log_file), pid_file=str(pid_file), tail=2)

    assert result["daemon"]["is_running"] is True
    assert result["lines"] == ["line2", "line3"]


def test_email_orders_logs_route_rejects_outside_data_root(monkeypatch, tmp_path: Path) -> None:
    _allow_tmp_api_paths(monkeypatch, tmp_path)

    with pytest.raises(HTTPException) as exc_info:
        get_email_order_logs(log_file=str(tmp_path.parent / "outside.log"))

    assert exc_info.value.status_code == 400
    assert "必须位于 data/ 目录内" in exc_info.value.detail
