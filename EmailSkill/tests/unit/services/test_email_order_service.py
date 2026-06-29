from __future__ import annotations

from pathlib import Path

from app.services.email_order_service import EmailOrderOptions, EmailOrderService
from app.repositories.runtime_store import save_rows


def _make_options(tmp_path: Path) -> EmailOrderOptions:
    return EmailOrderOptions(
        email="nancy@example.com",
        password="pwd",
        imap_host="imap.example.com",
        imap_port=993,
        smtp_host="smtp.example.com",
        smtp_port=465,
        mail_web_url="https://mail.example.com",
        folder="INBOX",
        todo_folder="待办邮件",
        attachment_name_contains=None,
        attachment_filter_primer_order_only=False,
        download_dir=tmp_path / "downloads",
        export_dir=tmp_path / "exports",
        guest_message_path=tmp_path / "guest.xlsx",
        sales_list_path=tmp_path / "sales.xlsx",
        emails_store_path=tmp_path / "emails.db",
        orders_store_path=tmp_path / "orders.db",
        web_url="https://mes.example.com",
        web_user="user",
        web_password="pwd",
        show_browser=False,
        eta_days=5,
    )


def test_run_does_not_login_mes_for_idle_attachment_review_scan(monkeypatch, tmp_path: Path) -> None:
    options = _make_options(tmp_path)
    save_rows(options.orders_store_path, [])
    processed_review_calls: list[object] = []

    def fake_process_attachment_review_confirmations(options, logger=None, session=None):
        processed_review_calls.append(session)
        return []

    def fail_mes_session(*args, **kwargs):
        raise AssertionError("MES should not be opened without source mail or confirmable orders")

    monkeypatch.setattr("app.services.email_order_service.run_followup_confirmation_step", lambda *args, **kwargs: [])
    monkeypatch.setattr("app.services.email_order_service.download_source_mails_step", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "app.services.email_order_service.load_active_attachment_review_rows",
        lambda path: [{"message_id": "<m1>", "status": "awaiting_customer_revision"}],
    )
    monkeypatch.setattr(
        "app.services.email_order_service.process_attachment_review_confirmations",
        fake_process_attachment_review_confirmations,
    )
    monkeypatch.setattr("app.services.email_order_service.mes_session", fail_mes_session)

    result = EmailOrderService().run(options, logger=lambda message: None)

    assert result == {"status": "ok", "processed_new_orders": 0, "confirmed_orders": 0}
    assert processed_review_calls == [None]


def test_runtime_status_summarizes_runtime_files(tmp_path: Path) -> None:
    emails_store = tmp_path / "emails.db"
    save_rows(
        emails_store,
        [
            {"message_id": "1", "is_processed": True, "updated_at": "2026-04-11 10:00:00"},
            {
                "message_id": "2",
                "is_processed": False,
                "updated_at": "2026-04-11 11:00:00",
                "attachment_review_tracking": True,
                "status": "awaiting_customer_revision",
                "attachment_path": str(tmp_path / "reviewed.xlsx"),
            },
            {
                "message_id": "3",
                "from_email": "todo@example.com",
                "subject": "失败邮件",
                "is_processed": False,
                "updated_at": "2026-04-11 11:30:00",
                "moved_to_todo": True,
                "todo_reason": "报价/导出/清洗失败",
                "todo_folder": "待办邮件",
                "todo_moved_at": "2026-04-11 11:30:00",
                "related_order_no": "Q1",
            },
            {
                "message_id": "4",
                "from_email": "todo2@example.com",
                "subject": "失败邮件",
                "is_processed": False,
                "updated_at": "2026-04-11 11:40:00",
                "moved_to_todo": True,
                "todo_reason": "交期规则未命中",
                "todo_folder": "引探待处理",
                "todo_moved_at": "2026-04-11 11:40:00",
                "related_order_no": "Q2",
            },
        ],
    )
    orders_store = tmp_path / "orders.db"
    save_rows(
        orders_store,
        [
            {
                "order_no": "Q1",
                "status": "已下单",
                "updated_at": "2026-04-11 12:00:00",
                "customer_name": "张三",
                "customer_unit": "东华大学",
                "price": "100.00",
            },
            {
                "order_no": "Q2",
                "status": "待确定",
                "updated_at": "2026-04-11 09:00:00",
                "customer_name": "李四",
                "customer_unit": "复旦大学",
                "price": "200.00",
            },
            {
                "order_no": "Q3",
                "status": "MES已确定",
                "updated_at": "2026-04-11 12:30:00",
                "customer_name": "王五",
                "customer_unit": "浙江大学",
                "price": "300.00",
            },
        ],
    )

    result = EmailOrderService().runtime_status(
        emails_store_path=emails_store,
        orders_store_path=orders_store,
    )

    assert result["emails"]["processed"] == 1
    assert result["emails"]["unprocessed"] == 3
    assert result["emails"]["todo"]["total"] == 2
    assert result["emails"]["todo"]["by_reason"] == [
        {"reason": "报价/导出/清洗失败", "count": 1},
        {"reason": "交期规则未命中", "count": 1},
    ]
    assert result["workflow"]["primer_processing_emails"] == 1
    assert result["workflow"]["primer_processing_by_subject"] == [
        {
            "subject": "失败邮件",
            "count": 1,
            "reasons": [
                {"reason": "交期规则未命中", "count": 1},
            ],
        }
    ]
    assert result["workflow"]["total_emails"] == 4
    assert result["workflow"]["processed_emails"] == 1
    assert result["workflow"]["todo_emails"] == 2
    assert result["workflow"]["primer_order_total"] == 3
    assert result["workflow"]["confirmed_order_total"] == 1
    assert result["workflow"]["waiting_confirmation_total"] == 1
    assert result["workflow"]["recent_primer_processing_emails"][0]["subject"] == "失败邮件"
    assert result["workflow"]["recent_primer_processing_emails"][0]["todo_folder"] == "引探待处理"
    assert result["workflow"]["ordered_orders"]["total"] == 1
    assert result["workflow"]["ordered_orders"]["recent"][0]["order_no"] == "Q3"
    assert result["workflow"]["ordered_orders"]["recent"][0]["customer_name"] == "王五"
    assert result["workflow"]["ordered_orders"]["recent"][0]["price"] == "300.00"
    assert result["workflow"]["waiting_confirmation_orders"]["total"] == 1
    assert result["workflow"]["waiting_confirmation_orders"]["recent"][0]["order_no"] == "Q2"
    assert result["orders"]["by_status"]["已下单"] == 1
    assert result["orders"]["ordered_orders"]["recent"][0]["customer_unit"] == "浙江大学"
    assert result["stores"]["emails_store_path"] == str(emails_store)
    assert result["stores"]["orders_store_path"] == str(orders_store)
    assert result["stores"]["emails_db_path"] == str(tmp_path / "emails.db")
    assert result["stores"]["orders_db_path"] == str(tmp_path / "orders.db")
    assert result["stores"]["emails_store_backend"] == "sqlite"
    assert result["stores"]["orders_store_backend"] == "sqlite"
    assert "emails_legacy_json_path" not in result["stores"]
    assert result["attachment_reviews"]["source"] == "emails.db"
    assert result["attachment_reviews"]["tracking"] == "email_payload"
    assert result["attachment_reviews"]["active"] == 1
    assert result["attachment_reviews"]["by_status"]["awaiting_customer_revision"] == 1
