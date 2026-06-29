from __future__ import annotations

import argparse

from app.cli.email_order_cli import build_options, build_parser, run_skill
from app.core.paths import (
    DEFAULT_GUEST_MESSAGE_PATH,
    DEFAULT_EMAILS_DB_PATH,
    DEFAULT_INPUT_DIR,
    DEFAULT_MAIL_AUTH_STATE_PATH,
    DEFAULT_OUTPUT_ROOT,
    DEFAULT_ORDERS_DB_PATH,
    DEFAULT_SALES_LIST_PATH,
)


def test_build_options_normalizes_paths(tmp_path) -> None:
    args = argparse.Namespace(
        email="a@example.com",
        password="secret",
        imap_host="imap.example.com",
        imap_port=993,
        smtp_host="smtp.example.com",
        smtp_port=465,
        mail_web_url="https://mail.example.com",
        folder="INBOX",
        todo_folder="TODO",
        attachment_name_contains=None,
        attachment_filter_primer_order_only=False,
        download_dir=str(tmp_path / "download"),
        export_dir=str(tmp_path / "export"),
        guest_message_path=str(tmp_path / "guest.xlsx"),
        sales_list_path=str(tmp_path / "sales.xlsx"),
        emails_store_path=str(tmp_path / "emails.db"),
        orders_store_path=str(tmp_path / "orders.db"),
        web_url="http://example.com",
        web_user="u",
        web_password="p",
        show_browser=False,
        eta_days=4,
        mail_login_account=None,
        mail_login_password=None,
        mail_auth_state_path=str(tmp_path / "auth.json"),
        poll_interval_minutes=0,
        poll_interval_seconds=0,
    )

    options = build_options(args)

    assert options.download_dir == (tmp_path / "download").resolve()
    assert options.mail_auth_state_path == (tmp_path / "auth.json").resolve()


def test_run_skill_calls_service(monkeypatch, tmp_path) -> None:
    args = argparse.Namespace(
        email="a@example.com",
        password="secret",
        imap_host="imap.example.com",
        imap_port=993,
        smtp_host="smtp.example.com",
        smtp_port=465,
        mail_web_url="https://mail.example.com",
        folder="INBOX",
        todo_folder="TODO",
        attachment_name_contains=None,
        attachment_filter_primer_order_only=False,
        download_dir=str(tmp_path / "download"),
        export_dir=str(tmp_path / "export"),
        guest_message_path=str(tmp_path / "guest.xlsx"),
        sales_list_path=str(tmp_path / "sales.xlsx"),
        emails_store_path=str(tmp_path / "emails.db"),
        orders_store_path=str(tmp_path / "orders.db"),
        web_url="http://example.com",
        web_user="u",
        web_password="p",
        show_browser=False,
        eta_days=4,
        mail_login_account=None,
        mail_login_password=None,
        mail_auth_state_path=str(tmp_path / "auth.json"),
        poll_interval_minutes=0,
        poll_interval_seconds=0,
    )

    called = {}

    def fake_run(self, options, logger):
        called["email"] = options.email
        return {"status": "ok"}

    monkeypatch.setattr("app.cli.email_order_cli.EmailOrderService.run", fake_run)

    result = run_skill(args)

    assert result == 0
    assert called["email"] == "a@example.com"


def test_run_skill_honors_poll_interval(monkeypatch, tmp_path) -> None:
    args = argparse.Namespace(
        email="a@example.com",
        password="secret",
        imap_host="imap.example.com",
        imap_port=993,
        smtp_host="smtp.example.com",
        smtp_port=465,
        mail_web_url="https://mail.example.com",
        folder="INBOX",
        todo_folder="TODO",
        attachment_name_contains=None,
        attachment_filter_primer_order_only=False,
        download_dir=str(tmp_path / "download"),
        export_dir=str(tmp_path / "export"),
        guest_message_path=str(tmp_path / "guest.xlsx"),
        sales_list_path=str(tmp_path / "sales.xlsx"),
        emails_store_path=str(tmp_path / "emails.db"),
        orders_store_path=str(tmp_path / "orders.db"),
        web_url="http://example.com",
        web_user="u",
        web_password="p",
        show_browser=False,
        eta_days=4,
        mail_login_account=None,
        mail_login_password=None,
        mail_auth_state_path=str(tmp_path / "auth.json"),
        poll_interval_minutes=0,
        poll_interval_seconds=2,
    )

    called = {"count": 0}

    def fake_run(self, options, logger):
        called["count"] += 1
        return {"status": "ok"}

    def fake_sleep(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr("app.cli.email_order_cli.EmailOrderService.run", fake_run)
    monkeypatch.setattr("app.cli.email_order_cli.time.sleep", fake_sleep)

    result = run_skill(args)

    assert result == 130
    assert called["count"] == 1


def test_build_parser_uses_project_runtime_defaults(monkeypatch) -> None:
    for name in (
        "ALIYUN_WEBMAIL_AUTH_STATE",
        "SKILL_DOWNLOAD_DIR",
        "SKILL_EXPORT_DIR",
        "SKILL_GUEST_MESSAGE_PATH",
        "SKILL_SALES_LIST_PATH",
        "SKILL_EMAILS_STORE_PATH",
        "SKILL_ORDERS_STORE_PATH",
    ):
        monkeypatch.delenv(name, raising=False)

    args = build_parser().parse_args([])

    assert args.mail_auth_state_path == str(DEFAULT_MAIL_AUTH_STATE_PATH)
    assert args.download_dir == str(DEFAULT_INPUT_DIR)
    assert args.export_dir == str(DEFAULT_OUTPUT_ROOT)
    assert args.guest_message_path == str(DEFAULT_GUEST_MESSAGE_PATH)
    assert args.sales_list_path == str(DEFAULT_SALES_LIST_PATH)
    assert args.emails_store_path == str(DEFAULT_EMAILS_DB_PATH)
    assert args.orders_store_path == str(DEFAULT_ORDERS_DB_PATH)


def test_build_parser_reads_attachment_filter_flag_from_env(monkeypatch) -> None:
    monkeypatch.setenv("SKILL_ATTACHMENT_FILTER_PRIMER_ORDER_ONLY", "1")

    args = build_parser().parse_args([])

    assert args.attachment_filter_primer_order_only is True
