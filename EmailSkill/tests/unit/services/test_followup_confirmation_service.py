from pathlib import Path

from app.repositories.runtime_store import load_rows, save_rows
from app.services.followup_confirmation_service import FollowupConfirmationOptions, pick_waiting_order_for_mail, process_followup_confirmations


def test_pick_waiting_order_for_mail_prefers_thread_match() -> None:
    orders = [
        {"customer_email": "a@example.com", "status": "待确定", "source_message_id": "<m1>", "order_no": "Q1"},
        {"customer_email": "a@example.com", "status": "待确定", "source_message_id": "<m2>", "order_no": "Q2"},
    ]

    matched = pick_waiting_order_for_mail(
        orders,
        sender_email="A@example.com",
        subject="Re: hello",
        in_reply_to="<m2>",
        references="",
    )

    assert matched is not None
    assert matched["order_no"] == "Q2"


def test_pick_waiting_order_for_mail_allows_order_number_subject_fallback() -> None:
    orders = [
        {"customer_email": "a@example.com", "status": "待确定", "source_message_id": "<m1>", "order_no": "Q1"},
    ]

    matched = pick_waiting_order_for_mail(
        orders,
        sender_email="a@example.com",
        subject="确认 Q1",
        in_reply_to="",
        references="",
    )

    assert matched is not None
    assert matched["order_no"] == "Q1"


def test_process_followup_confirmations_uses_customer_unit_and_name_from_order(monkeypatch, tmp_path: Path) -> None:
    orders_path = tmp_path / "orders.db"
    emails_path = tmp_path / "emails.db"
    snapshot_path = tmp_path / "quote_snapshot.png"
    snapshot_path.write_bytes(b"\x89PNG\r\n\x1a\nfakepng")
    save_rows(
        orders_path,
        [
            {
                "customer_email": "a@example.com",
                "status": "待确定",
                "source_message_id": "<m1>",
                "order_no": "Q1",
                "price": "100.00",
                "eta_days": 5,
                "customer_unit": "测试单位",
                "customer_name": "张三",
                "salesperson_name": "栗烨",
                "quote_snapshot_path": str(snapshot_path),
                "last_sent_subject": "Q1+测试单位-张三老师引物合成订单-2026.04.23",
                "last_sent_at": "2026年4月23日 10:59",
                "last_sent_body_text": "价格\n\n上一轮引用",
                "last_sent_body_html": "<html><body><p>价格</p><img src=\"data:image/png;base64,AAAA\"></body></html>",
                "last_sender_email": "sender@example.com",
            }
        ],
    )
    save_rows(emails_path, [])

    class FakeIMAP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def login(self, email_addr, email_password):
            return "OK", [b"LOGIN completed"]

        def select(self, folder):
            return "OK", [b""]

        def search(self, charset, criteria):
            return "OK", [b"1"]

        def fetch(self, msg_id, _parts):
            raw = (
                "From: A <a@example.com>\r\n"
                "Subject: Re: Q1\r\n"
                "Message-ID: <m2>\r\n"
                "In-Reply-To: <m1>\r\n"
                "Date: Wed, 09 Apr 2026 10:00:00 +0800\r\n"
                "Content-Type: text/plain; charset=utf-8\r\n"
                "\r\n"
                "确认下单\r\n"
            ).encode("utf-8")
            return "OK", [(b"1", raw)]

        def store(self, msg_id, op, flags):
            return "OK", [b""]

    sent = {}

    monkeypatch.setattr("app.services.followup_confirmation_service.imaplib.IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr("app.services.followup_confirmation_service.has_customer_confirmation_intent", lambda subject, body: True)
    monkeypatch.setattr("app.services.followup_confirmation_service.has_negative_or_delay_intent", lambda subject, body: False)

    def fake_send_reply_with_attachment(**kwargs):
        sent.update(kwargs)

    monkeypatch.setattr("app.services.followup_confirmation_service.send_reply_with_attachment", fake_send_reply_with_attachment)

    options = FollowupConfirmationOptions(
        email_addr="sender@example.com",
        email_password="pwd",
        imap_host="imap.example.com",
        imap_port=993,
        folder="INBOX",
        smtp_host="smtp.example.com",
        smtp_port=465,
        orders_store_path=orders_path,
        emails_store_path=emails_path,
        eta_days=4,
        todo_folder="待办邮件",
    )

    result = process_followup_confirmations(options, logger=lambda message: None)

    assert sent["order_no"] == "Q1"
    assert sent["customer_unit"] == "测试单位"
    assert sent["customer_name"] == "张三"
    assert sent["eta_days"] == 5
    assert sent["quoted_mail"] is not None
    assert sent["quoted_mail"].subject == "Q1+测试单位-张三老师引物合成订单-2026.04.23"
    assert "data:image/png;base64,AAAA" in sent["quoted_mail"].body_html
    assert result == ["Q1"]


def test_process_followup_confirmations_moves_mail_to_todo_unread_when_key_fields_missing(
    monkeypatch,
    tmp_path: Path,
) -> None:
    orders_path = tmp_path / "orders.db"
    emails_path = tmp_path / "emails.db"
    save_rows(
        orders_path,
        [
            {
                "customer_email": "a@example.com",
                "status": "待确定",
                "source_message_id": "<m1>",
                "order_no": "Q1",
                "price": "100.00",
                "eta_days": 0,
                "customer_unit": "测试单位",
                "customer_name": "张三",
            }
        ],
    )
    save_rows(emails_path, [])

    moved: list[dict[str, str]] = []

    class FakeIMAP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def login(self, email_addr, email_password):
            return "OK", [b"LOGIN completed"]

        def select(self, folder):
            return "OK", [b""]

        def search(self, charset, criteria):
            return "OK", [b"1"]

        def fetch(self, msg_id, _parts):
            raw = (
                "From: A <a@example.com>\r\n"
                "Subject: Re: Q1\r\n"
                "Message-ID: <m2>\r\n"
                "In-Reply-To: <m1>\r\n"
                "Date: Wed, 09 Apr 2026 10:00:00 +0800\r\n"
                "Content-Type: text/plain; charset=utf-8\r\n"
                "\r\n"
                "确认下单\r\n"
            ).encode("utf-8")
            return "OK", [(b"1", raw)]

        def store(self, msg_id, op, flags):
            return "OK", [b""]

    monkeypatch.setattr("app.services.followup_confirmation_service.imaplib.IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr("app.services.followup_confirmation_service.has_customer_confirmation_intent", lambda subject, body: True)
    monkeypatch.setattr("app.services.followup_confirmation_service.has_negative_or_delay_intent", lambda subject, body: False)
    monkeypatch.setattr(
        "app.services.followup_confirmation_service.move_mail_to_todo",
        lambda **kwargs: moved.append({"message_id": kwargs["message_id"], "todo_folder": kwargs["todo_folder"]}),
    )

    options = FollowupConfirmationOptions(
        email_addr="sender@example.com",
        email_password="pwd",
        imap_host="imap.example.com",
        imap_port=993,
        folder="INBOX",
        smtp_host="smtp.example.com",
        smtp_port=465,
        orders_store_path=orders_path,
        emails_store_path=emails_path,
        eta_days=4,
        todo_folder="待办邮件",
    )

    process_followup_confirmations(options, logger=lambda message: None)

    assert moved == [{"message_id": "<m2>", "todo_folder": "引探待处理"}]
    rows = load_rows(emails_path)
    assert len(rows) == 1
    assert rows[0]["message_id"] == "<m2>"
    assert rows[0]["is_processed"] is False
    assert rows[0]["moved_to_todo"] is True
    assert rows[0]["todo_reason"].startswith("待确定订单关键信息缺失")
    assert rows[0]["todo_folder"] == "引探待处理"


def test_process_followup_confirmations_gracefully_skips_imap_login_failure(monkeypatch, tmp_path: Path) -> None:
    orders_path = tmp_path / "orders.db"
    emails_path = tmp_path / "emails.db"
    save_rows(
        orders_path,
        [
            {
                "customer_email": "a@example.com",
                "status": "待确定",
                "source_message_id": "<m1>",
                "order_no": "Q1",
            }
        ],
    )
    save_rows(emails_path, [])

    class FakeIMAP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def login(self, email_addr, email_password):
            raise __import__("imaplib").IMAP4.error(b"LOGIN failed.")

    monkeypatch.setattr("app.services.followup_confirmation_service.imaplib.IMAP4_SSL", FakeIMAP)

    logs: list[str] = []
    options = FollowupConfirmationOptions(
        email_addr="sender@example.com",
        email_password="pwd",
        imap_host="imap.example.com",
        imap_port=993,
        folder="INBOX",
        smtp_host="smtp.example.com",
        smtp_port=465,
        orders_store_path=orders_path,
        emails_store_path=emails_path,
        eta_days=4,
        todo_folder="待办邮件",
    )

    result = process_followup_confirmations(options, logger=logs.append)

    assert result == []
    assert any("待确定订单确认邮件扫描失败" in message for message in logs)


def test_process_followup_confirmations_moves_mail_to_todo_when_salesperson_mapping_missing(
    monkeypatch,
    tmp_path: Path,
) -> None:
    orders_path = tmp_path / "orders.db"
    emails_path = tmp_path / "emails.db"
    save_rows(
        orders_path,
        [
            {
                "customer_email": "a@example.com",
                "status": "待确定",
                "source_message_id": "<m1>",
                "order_no": "Q1",
                "price": "100.00",
                "eta_days": 5,
                "customer_unit": "测试单位",
                "customer_name": "张三",
                "salesperson_name": "未知销售",
            }
        ],
    )
    save_rows(emails_path, [])

    moved: list[dict[str, str]] = []

    class FakeIMAP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def login(self, email_addr, email_password):
            return "OK", [b"LOGIN completed"]

        def select(self, folder):
            return "OK", [b""]

        def search(self, charset, criteria):
            return "OK", [b"1"]

        def fetch(self, msg_id, _parts):
            raw = (
                "From: A <a@example.com>\r\n"
                "Subject: Re: Q1\r\n"
                "Message-ID: <m2>\r\n"
                "In-Reply-To: <m1>\r\n"
                "Date: Wed, 09 Apr 2026 10:00:00 +0800\r\n"
                "Content-Type: text/plain; charset=utf-8\r\n"
                "\r\n"
                "确认下单\r\n"
            ).encode("utf-8")
            return "OK", [(b"1", raw)]

        def store(self, msg_id, op, flags):
            return "OK", [b""]

    monkeypatch.setattr("app.services.followup_confirmation_service.imaplib.IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr("app.services.followup_confirmation_service.has_customer_confirmation_intent", lambda subject, body: True)
    monkeypatch.setattr("app.services.followup_confirmation_service.has_negative_or_delay_intent", lambda subject, body: False)
    monkeypatch.setattr(
        "app.services.followup_confirmation_service.send_reply_with_attachment",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("should not send when salesperson mapping is missing")),
    )
    monkeypatch.setattr(
        "app.services.followup_confirmation_service.move_mail_to_todo",
        lambda **kwargs: moved.append({"message_id": kwargs["message_id"], "todo_folder": kwargs["todo_folder"]}),
    )

    options = FollowupConfirmationOptions(
        email_addr="sender@example.com",
        email_password="pwd",
        imap_host="imap.example.com",
        imap_port=993,
        folder="INBOX",
        smtp_host="smtp.example.com",
        smtp_port=465,
        orders_store_path=orders_path,
        emails_store_path=emails_path,
        eta_days=4,
        todo_folder="待办邮件",
    )

    result = process_followup_confirmations(options, logger=lambda message: None)

    assert result == []
    assert moved == [{"message_id": "<m2>", "todo_folder": "引探待处理"}]
    rows = load_rows(emails_path)
    assert rows[0]["todo_folder"] == "引探待处理"
    assert rows[0]["todo_reason"].startswith("待确定订单确认回信失败: 未找到有效销售姓名映射")
