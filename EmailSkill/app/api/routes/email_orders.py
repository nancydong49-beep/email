from __future__ import annotations

import os
from collections import deque
from pathlib import Path

from fastapi import APIRouter, Depends, Query

from app.api.runtime_config import optional_env, optional_int_env, required_env
from app.api.security import require_api_key
from app.api.path_guard import resolve_allowed_api_path
from app.core.paths import (
    DEFAULT_EMAILS_DB_PATH,
    DEFAULT_GUEST_MESSAGE_PATH,
    DEFAULT_INPUT_DIR,
    DEFAULT_MAIL_AUTH_STATE_PATH,
    DEFAULT_ORDERS_DB_PATH,
    DEFAULT_OUTPUT_ROOT,
    DEFAULT_RAG_DIR,
    DEFAULT_RUNTIME_DIR,
    DEFAULT_SALES_LIST_PATH,
)
from app.schemas.email_orders import EmailOrderRequest
from app.services.email_order_service import EmailOrderOptions, EmailOrderService


router = APIRouter(prefix="/email-orders", tags=["email-orders"], dependencies=[Depends(require_api_key)])
service = EmailOrderService()


def _tail_log_lines(log_file: Path, tail: int) -> list[str]:
    if not log_file.exists() or not log_file.is_file():
        return []
    tail_count = max(1, int(tail or 1))
    with log_file.open("r", encoding="utf-8", errors="replace") as handle:
        return list(deque((line.rstrip("\r\n") for line in handle), maxlen=tail_count))


@router.post("/run")
def run_email_order(request: EmailOrderRequest) -> dict:
    options = EmailOrderOptions(
        email=required_env("ALIYUN_EMAIL", label="邮箱账号"),
        password=required_env("ALIYUN_EMAIL_PASSWORD", label="邮箱授权码"),
        imap_host=optional_env("ALIYUN_IMAP_HOST", "imap.qiye.aliyun.com"),
        imap_port=optional_int_env("ALIYUN_IMAP_PORT", 993),
        smtp_host=optional_env("ALIYUN_SMTP_HOST", "smtp.qiye.aliyun.com"),
        smtp_port=optional_int_env("ALIYUN_SMTP_PORT", 465),
        mail_web_url=optional_env("ALIYUN_WEBMAIL_URL", "https://qiye.aliyun.com/alimail/"),
        folder=request.folder or optional_env("ALIYUN_EMAIL_FOLDER", "INBOX"),
        todo_folder=request.todo_folder or optional_env("ALIYUN_TODO_FOLDER", "待办邮件"),
        attachment_name_contains=request.attachment_name_contains,
        attachment_filter_primer_order_only=request.attachment_filter_primer_order_only,
        download_dir=resolve_allowed_api_path(request.download_dir, field_name="download_dir", default=DEFAULT_INPUT_DIR),
        export_dir=resolve_allowed_api_path(request.export_dir, field_name="export_dir", default=DEFAULT_OUTPUT_ROOT),
        guest_message_path=resolve_allowed_api_path(
            request.guest_message_path,
            field_name="guest_message_path",
            default=DEFAULT_GUEST_MESSAGE_PATH,
        ),
        sales_list_path=resolve_allowed_api_path(
            request.sales_list_path,
            field_name="sales_list_path",
            default=DEFAULT_SALES_LIST_PATH,
        ),
        emails_store_path=resolve_allowed_api_path(
            request.emails_store_path,
            field_name="emails_store_path",
            default=DEFAULT_EMAILS_DB_PATH,
        ),
        orders_store_path=resolve_allowed_api_path(
            request.orders_store_path,
            field_name="orders_store_path",
            default=DEFAULT_ORDERS_DB_PATH,
        ),
        web_url=required_env("DY_WEB_URL", label="MES 地址"),
        web_user=required_env("DY_WEB_USER", label="MES 账号"),
        web_password=required_env("DY_WEB_PASSWORD", label="MES 密码"),
        show_browser=request.show_browser,
        eta_days=request.eta_days,
        mail_login_account=os.getenv("ALIYUN_WEBMAIL_ACCOUNT", "").strip() or None,
        mail_login_password=os.getenv("ALIYUN_WEBMAIL_PASSWORD", "").strip() or None,
        mail_auth_state_path=resolve_allowed_api_path(
            request.mail_auth_state_path,
            field_name="mail_auth_state_path",
            default=DEFAULT_MAIL_AUTH_STATE_PATH,
        ),
        rag_corpus_dir=resolve_allowed_api_path(
            request.rag_corpus_dir,
            field_name="rag_corpus_dir",
            default=DEFAULT_RAG_DIR,
        ),
    )
    return service.run(options)


@router.get("/status")
def get_email_order_status() -> dict:
    return service.runtime_status(
        emails_store_path=DEFAULT_EMAILS_DB_PATH,
        orders_store_path=DEFAULT_ORDERS_DB_PATH,
    )


@router.get("/logs")
def get_email_order_logs(
    log_file: str | None = Query(default=None),
    pid_file: str | None = Query(default=None),
    tail: int = Query(default=100, ge=1, le=1000),
) -> dict:
    resolved_log_file = resolve_allowed_api_path(
        log_file,
        field_name="log_file",
        default=DEFAULT_RUNTIME_DIR / "email_order_daemon.log",
    )
    resolved_pid_file = resolve_allowed_api_path(
        pid_file,
        field_name="pid_file",
        default=DEFAULT_RUNTIME_DIR / "email_order_daemon.pid",
    )

    pid_text = ""
    if resolved_pid_file.exists():
        pid_text = resolved_pid_file.read_text(encoding="utf-8", errors="replace").strip()
    is_running = False
    if pid_text.isdigit():
        try:
            os.kill(int(pid_text), 0)
            is_running = True
        except OSError:
            is_running = False

    return {
        "status": "ok",
        "log_file": str(resolved_log_file),
        "pid_file": str(resolved_pid_file),
        "daemon": {
            "pid": int(pid_text) if pid_text.isdigit() else None,
            "is_running": is_running,
        },
        "tail": tail,
        "lines": _tail_log_lines(resolved_log_file, tail),
    }
