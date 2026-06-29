from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.adapters.mes.api_client import MesApiValidationError
from app.domain.models.autofix import StructuredError
from app.domain.models.mail import MailAttachment
from app.domain.models.mail import ImportResult
from app.repositories.runtime_store import load_rows
from app.services.delivery_eta_service import DeliveryEtaResult
from app.services.email_order_steps import (
    build_processed_message_ids,
    collect_confirmable_order_numbers,
    download_source_mails_step,
    export_quote_artifacts_step,
    has_no_work,
    import_source_mail_step,
    persist_order_and_email_state_step,
    process_attachment_review_confirmations,
    process_source_mail_step,
    resolve_intent_step,
    send_reply_step,
    unset_proxy_env,
)


def test_unset_proxy_env_removes_http_proxy_vars(monkeypatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://proxy")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy")
    monkeypatch.setenv("http_proxy", "http://proxy")
    monkeypatch.setenv("https_proxy", "http://proxy")

    unset_proxy_env()

    assert "HTTP_PROXY" not in os.environ
    assert "HTTPS_PROXY" not in os.environ
    assert "http_proxy" not in os.environ
    assert "https_proxy" not in os.environ


def test_has_no_work_checks_mail_and_order_status(monkeypatch, tmp_path) -> None:
    options = type(
        "Options",
        (),
        {
            "orders_store_path": tmp_path / "orders.db",
        },
    )()

    monkeypatch.setattr("app.services.email_order_steps.load_rows", lambda path: [{"order_no": "Q1", "status": "已下单"}])
    assert has_no_work([], options) is False
    assert has_no_work([object()], options) is False

    monkeypatch.setattr("app.services.email_order_steps.load_rows", lambda path: [])
    assert has_no_work([], options) is True


def test_resolve_intent_step_returns_reply_mode(monkeypatch, tmp_path) -> None:
    source_mail = MailAttachment(
        sender="Nancy <nancy@example.com>",
        sender_email="nancy@example.com",
        subject="报价确认",
        message_id="m1",
        date="2026-03-30",
        msg_uid="1",
        local_path=tmp_path / "mail.xlsx",
        body_text="请直接安排下单",
    )
    monkeypatch.setattr("app.services.email_order_steps.extract_customer_unit_and_name", lambda path: ("测试单位", "测试姓名"))
    monkeypatch.setattr(
        "app.services.email_order_steps.classify_new_order_intent",
        lambda subject, body_text, logger=None: {
            "label": "direct_order",
            "confidence": 0.95,
            "reason": "直接下单",
            "action": "reply_direct_synthesis_and_set_ordered",
            "source": "rule",
        },
    )

    resolution = resolve_intent_step(source_mail, options=object(), logger=lambda message: None)

    assert resolution.customer_unit == "测试单位"
    assert resolution.customer_name == "测试姓名"
    assert resolution.normalized_state == "direct_order"
    assert resolution.reply_mode == "direct_synthesis"


def test_service_helpers_are_reexported_from_steps() -> None:
    rows = [
        {"message_id": "m1", "is_processed": True},
        {"message_id": "m2", "is_processed": False},
        {"order_no": "Q1", "status": "已下单"},
        {"order_no": "Q1", "status": "已下单"},
    ]

    assert build_processed_message_ids(rows) == {"m1"}
    assert collect_confirmable_order_numbers(rows) == ["Q1"]


def test_download_source_mails_step_filters_non_primer_attachments(monkeypatch, tmp_path) -> None:
    primer_mail = MailAttachment(
        sender="A <a@example.com>",
        sender_email="a@example.com",
        subject="引物下单",
        message_id="m1",
        date="2026-04-20",
        msg_uid="1",
        local_path=tmp_path / "primer.xlsx",
        body_text="附件请处理",
    )
    non_primer_mail = MailAttachment(
        sender="B <b@example.com>",
        sender_email="b@example.com",
        subject="其他业务",
        message_id="m2",
        date="2026-04-20",
        msg_uid="2",
        local_path=tmp_path / "other.xlsx",
        body_text="这不是引物",
    )
    moved_calls: list[dict[str, str]] = []
    upserted: list[dict[str, object]] = []

    monkeypatch.setattr("app.services.email_order_steps.load_rows", lambda path: [])
    monkeypatch.setattr("app.services.email_order_steps.build_processed_message_ids", lambda rows: set())
    monkeypatch.setattr(
        "app.services.email_order_steps.download_unread_excel_attachments",
        lambda **kwargs: [primer_mail, non_primer_mail],
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.is_primer_order_excel",
        lambda path: path.name == "primer.xlsx",
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.move_mail_to_folder",
        lambda **kwargs: moved_calls.append(
            {
                "message_id": kwargs["message_id"],
                "msg_uid": kwargs["msg_uid"],
                "target_folder": kwargs["target_folder"],
            }
        ),
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.upsert_email_row",
        lambda path, row: upserted.append(row),
    )

    options = type(
        "Options",
        (),
        {
            "email": "nancy@example.com",
            "password": "pwd",
            "imap_host": "imap.example.com",
            "imap_port": 993,
            "folder": "INBOX",
            "todo_folder": "待办邮件",
            "download_dir": tmp_path / "input",
            "emails_store_path": tmp_path / "emails.db",
            "attachment_name_contains": None,
            "attachment_filter_primer_order_only": True,
        },
    )()

    result = download_source_mails_step(options, logger=lambda message: None)

    assert result == [primer_mail]
    assert moved_calls == [{"message_id": "m2", "msg_uid": "2", "target_folder": "待办邮件"}]
    assert upserted[0]["message_id"] == "m2"
    assert upserted[0]["is_processed"] is True
    assert upserted[0]["status"] == "ignored_non_primer_attachment"
    assert upserted[0]["ignored_folder"] == "待办邮件"
    assert upserted[0]["ignored_reason"] == "附件不符合引物订单模板"


def test_process_source_mail_step_skips_non_primer_attachment_before_mes(monkeypatch, tmp_path) -> None:
    source_mail = MailAttachment(
        sender="B <b@example.com>",
        sender_email="b@example.com",
        subject="其他业务",
        message_id="m2",
        date="2026-04-22",
        msg_uid="2",
        local_path=tmp_path / "other.xlsx",
        body_text="这不是引物",
    )
    moved: list[dict[str, object]] = []
    imported = {"called": False}

    monkeypatch.setattr("app.services.email_order_steps.is_primer_order_excel", lambda path: False)
    monkeypatch.setattr(
        "app.services.email_order_steps.move_source_mail_to_non_primer_unread",
        lambda **kwargs: moved.append({"message_id": kwargs["source_mail"].message_id, "reason": kwargs["reason"]}),
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.import_source_mail_step",
        lambda *args, **kwargs: imported.__setitem__("called", True),
    )

    options = type("Options", (), {"attachment_filter_primer_order_only": True})()

    process_source_mail_step(source_mail, session=object(), options=options, logger=lambda message: None)

    assert moved == [{"message_id": "m2", "reason": "入口模板校验未通过，跳过 MES 导入"}]
    assert imported["called"] is False


def test_export_quote_artifacts_step_returns_none_when_export_fails(monkeypatch, tmp_path) -> None:
    called = {"cleanup": False, "amount": False}
    logs: list[str] = []

    class FakeClient:
        def create_and_price_quote_order(self, *, production_order_id, discount):
            return {
                "created": {"data": {"quoteOrderNumber": "YW1"}},
                "priced": {
                    "persisted": {
                        "data": {
                            "discountPrice": 123.45,
                            "totalPrice": 123.45,
                        }
                    }
                },
            }

        def export_quote_excel(self, *, quote_order_number, output_dir, english):
            raise RuntimeError("导出接口错误: 500 boom")

        @staticmethod
        def _extract_data(payload):
            return payload["data"]

    monkeypatch.setattr(
        "app.services.email_order_steps.cleanup_quote_excel",
        lambda path: called.__setitem__("cleanup", True),
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.extract_quote_total_amount",
        lambda path: called.__setitem__("amount", True),
    )

    options = type(
        "Options",
        (),
        {
            "export_dir": tmp_path / "output",
        },
    )()
    session = type("Session", (), {"client": FakeClient()})()

    result = export_quote_artifacts_step(
        ImportResult(production_order_number="Q1", production_order_id=101),
        session=session,
        options=options,
        logger=logs.append,
    )

    assert result is None
    assert called == {"cleanup": False, "amount": False}
    assert any("quote_order_number=YW1" in message for message in logs)
    assert any("production_order_id=101" in message for message in logs)
    assert any("报价导出诊断信息:" in message and '"quoteOrderNumber": "YW1"' in message for message in logs)


def test_export_quote_artifacts_step_uses_cleaned_file_for_amount(monkeypatch, tmp_path) -> None:
    captured: dict[str, Path] = {}
    quote_path = tmp_path / "quote.xlsx"
    quote_path.write_text("quote", encoding="utf-8")
    cleaned_path = tmp_path / "quote_cleaned.xlsx"
    cleaned_path.write_text("cleaned", encoding="utf-8")
    class FakeClient:
        def create_and_price_quote_order(self, *, production_order_id, discount):
            return {
                "created": {"data": {"quoteOrderNumber": "YW1"}},
                "priced": {
                    "persisted": {
                        "data": {
                            "discountPrice": 888.0,
                            "totalPrice": 888.0,
                        }
                    }
                },
            }

        def export_quote_excel(self, *, quote_order_number, output_dir, english):
            return quote_path

        @staticmethod
        def _extract_data(payload):
            return payload["data"]

    monkeypatch.setattr(
        "app.services.email_order_steps.cleanup_quote_excel",
        lambda path: __import__("app.domain.models.quote", fromlist=["CleanupResult"]).CleanupResult(
            cleaned_path=cleaned_path,
            original_copy_path=quote_path,
        ),
    )

    def fake_extract_quote_total_amount(path):
        captured["amount_input"] = path
        return "888.00"

    monkeypatch.setattr("app.services.email_order_steps.extract_quote_total_amount", fake_extract_quote_total_amount)

    options = type(
        "Options",
        (),
        {
            "export_dir": tmp_path / "output",
        },
    )()
    session = type("Session", (), {"client": FakeClient()})()

    result = export_quote_artifacts_step(
        ImportResult(production_order_number="Q1", production_order_id=101),
        session=session,
        options=options,
        logger=lambda message: None,
    )

    assert result is not None
    assert captured["amount_input"] == cleaned_path


def test_import_source_mail_step_returns_customer_review_after_mes_validation_errors(monkeypatch, tmp_path: Path) -> None:
    source_mail = MailAttachment(
        sender="Nancy <nancy@example.com>",
        sender_email="nancy@example.com",
        subject="报价确认",
        message_id="m1",
        date="2026-04-08",
        msg_uid="1",
        local_path=tmp_path / "mail.xlsx",
        body_text="请处理",
    )
    source_mail.local_path.write_text("placeholder", encoding="utf-8")
    llm_fixed = tmp_path / "llm_fixed.xlsx"
    llm_fixed.write_text("llm", encoding="utf-8")
    (tmp_path / "llm_fixed_review_audit.json").write_text(
        '{"applied_changes":[{"row_number":13,"column_name":"5\'修饰","old_value":"5\'FAM","new_value":"5\'6-FAM"},{"row_number":14,"column_name":"溶解浓度(uM)","old_value":null,"new_value":10}]}',
        encoding="utf-8",
    )

    autofix_calls: list[dict[str, object]] = []

    def fake_run_mes_excel_autofix(*, excel_path, rag_corpus_dir=None, structured_errors=None):
        autofix_calls.append(
            {
                "excel_path": excel_path,
                "structured_errors": structured_errors,
            }
        )
        return llm_fixed

    import_calls: list[Path] = []

    def fake_import_excel_via_api(session, excel_path, options):
        import_calls.append(excel_path)
        if excel_path == source_mail.local_path:
            raise MesApiValidationError(
                "200 OK: 原始文件校验失败",
                [{"fullCellRef": "'订单表格'!E13", "message": "5'修饰类型不正确"}],
            )
        return ImportResult(production_order_number="Q1", production_order_id=101)

    monkeypatch.setattr("app.services.email_order_steps.run_mes_excel_autofix", fake_run_mes_excel_autofix)
    monkeypatch.setattr("app.services.email_order_steps._import_excel_via_api", fake_import_excel_via_api)
    monkeypatch.setattr(
        "app.services.email_order_steps.read_excel_context",
        lambda path: (12, {"5'修饰": 5}, {}, {}, "订单表格"),
    )
    monkeypatch.setattr("app.services.email_order_steps.move_mail_to_todo", lambda **kwargs: None)
    monkeypatch.setattr("app.services.email_order_steps.update_email_processed", lambda *args, **kwargs: None)

    options = type(
        "Options",
        (),
        {
            "rag_corpus_dir": tmp_path / "rag",
            "email": "nancy@example.com",
            "password": "pwd",
            "imap_host": "imap.example.com",
            "imap_port": 993,
            "folder": "INBOX",
            "todo_folder": "待办邮件",
            "emails_store_path": tmp_path / "emails.db",
        },
    )()
    session = object()

    result = import_source_mail_step(source_mail, session, options, logger=lambda message: None)

    assert result is not None
    assert result.customer_review_required is True
    assert result.reviewed_attachment_path == llm_fixed
    assert result.review_summary_lines == [
        "第13行 5'修饰：5'FAM -> 5'6-FAM",
        "第14行 溶解浓度(uM)：空 -> 10",
    ]
    assert import_calls == [source_mail.local_path]
    assert len(autofix_calls) == 1
    assert autofix_calls[0]["structured_errors"] == [
        StructuredError(
            row_number=13,
            column_name="5'修饰",
            error_type="mes_validation",
            raw_message="5'修饰类型不正确",
        )
    ]


def test_process_source_mail_step_moves_mail_to_todo_unread_when_late_stage_fails(monkeypatch, tmp_path: Path) -> None:
    source_mail = MailAttachment(
        sender="Nancy <nancy@example.com>",
        sender_email="nancy@example.com",
        subject="报价确认",
        message_id="m1",
        date="2026-04-08",
        msg_uid="1",
        local_path=tmp_path / "mail.xlsx",
        body_text="请处理",
    )
    source_mail.local_path.write_text("placeholder", encoding="utf-8")
    moved: list[dict[str, object]] = []

    monkeypatch.setattr(
        "app.services.email_order_steps.import_source_mail_step",
        lambda *args, **kwargs: ImportResult(production_order_number="Q1", production_order_id=101),
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.export_quote_artifacts_step",
        lambda *args, **kwargs: type(
            "Artifacts",
            (),
            {
                "quote_result": type("QuoteResult", (), {"production_order_number": "Q1"})(),
                "total_amount": "100.00",
                "cleanup_result": type("Cleanup", (), {"cleaned_path": tmp_path / "quote.xlsx"})(),
            },
        )(),
    )
    monkeypatch.setattr("app.services.email_order_steps.resolve_delivery_eta_step", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("eta failed")))
    monkeypatch.setattr(
        "app.services.email_order_steps.move_mail_to_todo",
        lambda **kwargs: moved.append({"message_id": kwargs["message_id"], "todo_folder": kwargs["todo_folder"]}),
    )
    processed_updates: list[dict[str, object]] = []
    monkeypatch.setattr(
        "app.services.email_order_steps.update_email_processed",
        lambda path, message_id, is_processed, related_order_no="": processed_updates.append(
            {
                "message_id": message_id,
                "is_processed": is_processed,
                "related_order_no": related_order_no,
            }
        ),
    )

    options = type(
        "Options",
        (),
        {
            "email": "nancy@example.com",
            "password": "pwd",
            "imap_host": "imap.example.com",
            "imap_port": 993,
            "folder": "INBOX",
            "todo_folder": "待办邮件",
            "emails_store_path": tmp_path / "emails.db",
        },
    )()

    process_source_mail_step(source_mail, session=object(), options=options, logger=lambda message: None)

    assert moved == [{"message_id": "m1", "todo_folder": "引探待处理"}]
    assert processed_updates == [{"message_id": "m1", "is_processed": False, "related_order_no": "Q1"}]
    rows = load_rows(tmp_path / "emails.db")
    assert rows[0]["moved_to_todo"] is True
    assert rows[0]["todo_reason"].startswith("邮件后续处理失败")
    assert rows[0]["todo_folder"] == "引探待处理"


def test_process_source_mail_step_records_pending_attachment_review(monkeypatch, tmp_path: Path) -> None:
    source_mail = MailAttachment(
        sender="Nancy <nancy@example.com>",
        sender_email="nancy@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-04-08",
        msg_uid="1",
        local_path=tmp_path / "mail.xlsx",
        body_text="请处理",
    )
    source_mail.local_path.write_text("placeholder", encoding="utf-8")
    reviewed_path = tmp_path / "mail_reviewed.xlsx"
    reviewed_path.write_text("reviewed", encoding="utf-8")

    monkeypatch.setattr(
        "app.services.email_order_steps.import_source_mail_step",
        lambda *args, **kwargs: ImportResult(
            production_order_number=None,
            customer_review_required=True,
            reviewed_attachment_path=reviewed_path,
            review_summary_lines=["第13行 5'修饰：5'FAM -> 5'6-FAM"],
        ),
    )
    monkeypatch.setattr("app.services.email_order_steps.extract_customer_unit_and_name", lambda path: ("测试单位", "张三"))
    monkeypatch.setattr("app.services.email_order_steps.send_reply_with_attachment", lambda **kwargs: None)
    monkeypatch.setattr("app.services.email_order_steps.mark_mail_as_seen", lambda **kwargs: None)
    monkeypatch.setattr("app.services.email_order_steps.update_email_processed", lambda *args, **kwargs: None)

    options = type(
        "Options",
        (),
        {
            "email": "nancy@example.com",
            "password": "pwd",
            "imap_host": "imap.example.com",
            "imap_port": 993,
            "smtp_host": "smtp.example.com",
            "smtp_port": 465,
            "folder": "INBOX",
            "todo_folder": "待办邮件",
            "emails_store_path": tmp_path / "emails.db",
        },
    )()

    process_source_mail_step(source_mail, session=object(), options=options, logger=lambda message: None)

    from app.repositories.runtime_store import load_rows

    rows = load_rows(options.emails_store_path)
    tracked = next(row for row in rows if row["message_id"] == "<m1>")
    assert tracked["attachment_review_tracking"] is True
    assert tracked["attachment_path"] == str(reviewed_path)
    assert tracked["origin_message_id"] == "<m1>"


def test_send_reply_step_ccs_sales_and_business_for_confirmed_order(monkeypatch, tmp_path: Path) -> None:
    source_mail = MailAttachment(
        sender="Nancy <nancy@example.com>",
        sender_email="nancy@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-04-08",
        msg_uid="1",
        local_path=tmp_path / "mail.xlsx",
        body_text="请处理",
    )
    source_mail.local_path.write_text("placeholder", encoding="utf-8")
    captured: dict[str, object] = {}

    monkeypatch.setattr("app.services.email_order_steps.extract_sales_name", lambda path: "栗烨")
    monkeypatch.setattr("app.services.email_order_steps.send_reply_with_attachment", lambda **kwargs: captured.update(kwargs))

    artifacts = type(
        "Artifacts",
        (),
        {
            "total_amount": "100.00",
            "cleanup_result": type("Cleanup", (), {"cleaned_path": tmp_path / "quote.xlsx"})(),
        },
    )()
    intent_resolution = type(
        "IntentResolution",
        (),
        {
            "customer_unit": "测试单位",
            "customer_name": "张三",
            "reply_mode": "direct_synthesis",
        },
    )()
    options = type(
        "Options",
        (),
        {
            "email": "sender@example.com",
            "password": "pwd",
            "smtp_host": "smtp.example.com",
            "smtp_port": 465,
        },
    )()

    send_reply_step(
        source_mail=source_mail,
        order_no="Q1",
        artifacts=artifacts,
        intent_resolution=intent_resolution,
        eta_days=5,
        options=options,
        logger=lambda message: None,
    )

    assert captured["cc_emails"] == ["liye@dynegene.com", "muwei@dynegene.com"]


def test_send_reply_step_raises_when_salesperson_mapping_missing(monkeypatch, tmp_path: Path) -> None:
    source_mail = MailAttachment(
        sender="Nancy <nancy@example.com>",
        sender_email="nancy@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-04-08",
        msg_uid="1",
        local_path=tmp_path / "mail.xlsx",
        body_text="请处理",
    )
    source_mail.local_path.write_text("placeholder", encoding="utf-8")

    monkeypatch.setattr("app.services.email_order_steps.extract_sales_name", lambda path: "未知销售")
    monkeypatch.setattr(
        "app.services.email_order_steps.send_reply_with_attachment",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("should not send when salesperson mapping is missing")),
    )

    artifacts = type(
        "Artifacts",
        (),
        {
            "total_amount": "100.00",
            "cleanup_result": type("Cleanup", (), {"cleaned_path": tmp_path / "quote.xlsx"})(),
        },
    )()
    intent_resolution = type(
        "IntentResolution",
        (),
        {
            "customer_unit": "测试单位",
            "customer_name": "张三",
            "reply_mode": "direct_synthesis",
        },
    )()
    options = type(
        "Options",
        (),
        {
            "email": "sender@example.com",
            "password": "pwd",
            "smtp_host": "smtp.example.com",
            "smtp_port": 465,
        },
    )()

    with pytest.raises(RuntimeError, match="未找到有效销售姓名映射"):
        send_reply_step(
            source_mail=source_mail,
            order_no="Q1",
            artifacts=artifacts,
            intent_resolution=intent_resolution,
            eta_days=5,
            options=options,
            logger=lambda message: None,
        )


def test_persist_order_and_email_state_step_writes_final_status_without_transition(monkeypatch, tmp_path: Path) -> None:
    from app.repositories.runtime_store import load_rows, save_rows

    source_mail = MailAttachment(
        sender="Nancy <nancy@example.com>",
        sender_email="nancy@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-04-08",
        msg_uid="1",
        local_path=tmp_path / "mail.xlsx",
        body_text="请报价",
    )
    emails_path = tmp_path / "emails.db"
    orders_path = tmp_path / "orders.db"
    save_rows(
        emails_path,
        [
            {
                "message_id": "<m1>",
                "from_email": "nancy@example.com",
                "subject": "报价确认",
                "is_processed": False,
            }
        ],
    )
    options = type(
        "Options",
        (),
        {
            "emails_store_path": emails_path,
            "orders_store_path": orders_path,
        },
    )()

    monkeypatch.setattr(
        "app.services.email_order_steps.update_order_status",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("status should be written during upsert")),
    )

    persist_order_and_email_state_step(
        source_mail=source_mail,
        order_no="Q1",
        total_amount="100.00",
        eta_days=5,
        customer_unit="测试单位",
        customer_name="张三",
        normalized_state="waiting_confirmation",
        options=options,
    )

    orders = load_rows(orders_path)
    emails = load_rows(emails_path)
    assert orders[0]["order_no"] == "Q1"
    assert orders[0]["status"] == "待确定"
    assert emails[0]["related_order_no"] == "Q1"


def test_process_attachment_review_confirmations_continues_quote_flow(monkeypatch, tmp_path: Path) -> None:
    from app.repositories.runtime_store import load_rows, save_rows

    reviewed_path = tmp_path / "mail_reviewed.xlsx"
    reviewed_path.write_text("reviewed", encoding="utf-8")
    orders_path = tmp_path / "orders.db"
    emails_path = tmp_path / "emails.db"
    save_rows(
        emails_path,
        [
            {
                "message_id": "<m1>",
                "from_email": "a@example.com",
                "subject": "原始订单",
                "body_content": "请报价",
                "is_processed": True,
                "attachment_review_tracking": True,
                "customer_unit": "测试单位",
                "customer_name": "张三",
                "sender_email": "a@example.com",
                "origin_message_id": "<m1>",
                "thread_id": "<m1>",
                "attachment_path": str(reviewed_path),
                "latest_customer_excel_path": str(reviewed_path),
                "status": "awaiting_customer_revision",
            }
        ],
    )
    save_rows(orders_path, [])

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
                "Subject: Re: 附件修正确认\r\n"
                "Message-ID: <m2>\r\n"
                "In-Reply-To: <m1>\r\n"
                "Date: Wed, 09 Apr 2026 10:00:00 +0800\r\n"
                "Content-Type: text/plain; charset=utf-8\r\n"
                "\r\n"
                "修改没问题，请继续\r\n"
            ).encode("utf-8")
            return "OK", [(b"1", raw)]

        def store(self, msg_id, op, flags):
            return "OK", [b""]

    sent: dict[str, object] = {}
    monkeypatch.setattr("app.services.email_order_steps.imaplib.IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(
        "app.services.email_order_steps._import_excel_via_api",
        lambda session, excel_path, options: ImportResult(production_order_number="Q1", production_order_id=101),
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.export_quote_artifacts_step",
        lambda *args, **kwargs: type(
            "Artifacts",
            (),
            {
                "quote_result": type("QuoteResult", (), {"production_order_number": "Q1"})(),
                "total_amount": "100.00",
                "cleanup_result": type("Cleanup", (), {"cleaned_path": tmp_path / "quote.xlsx"})(),
            },
        )(),
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.resolve_delivery_eta_step",
        lambda *args, **kwargs: DeliveryEtaResult(
            eta_days=5,
            eta_text="3-5自然日",
            category="HPLC",
            total_order_count=10,
            total_bases=250,
            total_od_amount=6.0,
            matched_rule_row=12,
        ),
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.classify_new_order_intent",
        lambda *args, **kwargs: {
            "label": "inquiry",
            "confidence": 0.9,
            "reason": "原始邮件为询价",
            "action": "reply_inquiry_and_set_waiting",
            "source": "test",
        },
    )
    monkeypatch.setattr("app.services.email_order_steps.send_reply_with_attachment", lambda **kwargs: sent.update(kwargs))

    options = type(
        "Options",
        (),
        {
            "email": "nancy@example.com",
            "password": "pwd",
            "imap_host": "imap.example.com",
            "imap_port": 993,
            "smtp_host": "smtp.example.com",
            "smtp_port": 465,
            "folder": "INBOX",
            "todo_folder": "待办邮件",
            "emails_store_path": emails_path,
            "orders_store_path": orders_path,
            "rag_corpus_dir": tmp_path / "rag",
        },
    )()

    processed = process_attachment_review_confirmations(
        session=type("Session", (), {"client": object()})(),
        options=options,
        logger=lambda message: None,
    )

    assert processed == ["Q1"]
    assert sent["order_no"] == "Q1"
    assert sent["reply_mode"] == "inquiry_confirm"
    assert sent["original_attachment_path"] == reviewed_path
    assert sent["eta_display_text"] == "3-5自然日"
    rows = load_rows(emails_path)
    tracked = next(row for row in rows if row["message_id"] == "<m1>")
    assert tracked["status"] == "已确认已回复"


def test_process_attachment_review_confirmations_applies_customer_revision_without_mes(monkeypatch, tmp_path: Path) -> None:
    from openpyxl import Workbook, load_workbook

    from app.repositories.runtime_store import load_rows, save_rows

    reviewed_path = tmp_path / "mail_reviewed.xlsx"
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    headers = ["引物ID", "引物种类", "引物名称", "引物序列", "3'修饰", "每管OD值"]
    for column, header in enumerate(headers, start=1):
        worksheet.cell(12, column).value = header
    worksheet.cell(13, 1).value = "P1"
    worksheet.cell(13, 3).value = "name1"
    worksheet.cell(13, 4).value = "ATCG"
    worksheet.cell(14, 1).value = "P2"
    worksheet.cell(14, 3).value = "name2"
    worksheet.cell(14, 4).value = "ATCG"
    workbook.save(reviewed_path)

    emails_path = tmp_path / "emails.db"
    save_rows(
        emails_path,
        [
            {
                "message_id": "<m1>",
                "from_email": "a@example.com",
                "subject": "附件修正确认",
                "body_content": "请确认修正",
                "is_processed": True,
                "attachment_review_tracking": True,
                "customer_unit": "测试单位",
                "customer_name": "张三",
                "sender_email": "a@example.com",
                "origin_message_id": "<m1>",
                "thread_id": "<m1>",
                "attachment_path": str(reviewed_path),
                "latest_customer_excel_path": str(reviewed_path),
                "status": "awaiting_customer_revision",
            }
        ],
    )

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
                "Subject: Re: 附件修正确认\r\n"
                "Message-ID: <m2>\r\n"
                "In-Reply-To: <m1>\r\n"
                "Date: Wed, 09 Apr 2026 10:00:00 +0800\r\n"
                "Content-Type: text/plain; charset=utf-8\r\n"
                "\r\n"
                "第13行3端修饰改成3'BHQ1，第14行每管OD调到2\r\n"
            ).encode("utf-8")
            return "OK", [(b"1", raw)]

        def store(self, msg_id, op, flags):
            return "OK", [b""]

    sent: dict[str, object] = {}
    monkeypatch.setenv("CUSTOMER_REVISION_LLM_API_KEY", "token")
    monkeypatch.setattr("app.services.email_order_steps.imaplib.IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(
        "app.services.customer_revision_service.call_chat_json",
        lambda **kwargs: {
            "intent": "revision_request",
            "confidence": 0.91,
            "patches": [
                {"row_number": 13, "column_name": "3'修饰", "new_value": "3'BHQ1"},
                {"row_number": 14, "column_name": "每管OD", "new_value": 2},
            ],
            "reason": "客户要求继续修改附件",
        },
    )
    monkeypatch.setattr(
        "app.services.email_order_steps._import_excel_via_api",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("MES should not run before customer confirms")),
    )
    monkeypatch.setattr("app.services.email_order_steps.send_reply_with_attachment", lambda **kwargs: sent.update(kwargs))

    options = type(
        "Options",
        (),
        {
            "email": "nancy@example.com",
            "password": "pwd",
            "imap_host": "imap.example.com",
            "imap_port": 993,
            "smtp_host": "smtp.example.com",
            "smtp_port": 465,
            "folder": "INBOX",
            "todo_folder": "待办邮件",
            "emails_store_path": emails_path,
            "orders_store_path": tmp_path / "orders.db",
            "rag_corpus_dir": tmp_path / "rag",
        },
    )()

    processed = process_attachment_review_confirmations(
        session=type("Session", (), {"client": object()})(),
        options=options,
        logger=lambda message: None,
    )

    rev_path = tmp_path / "quote_rev_1.xlsx"
    assert processed == []
    assert sent["reply_mode"] == "attachment_review"
    assert sent["review_attachment_path"] == rev_path
    rows = load_rows(emails_path)
    tracked = next(row for row in rows if row["message_id"] == "<m1>")
    assert tracked["status"] == "awaiting_customer_revision"
    assert tracked["current_revision_number"] == 1
    assert tracked["latest_customer_excel_path"] == str(rev_path)
    workbook = load_workbook(rev_path)
    worksheet = workbook["订单表格"]
    assert worksheet.cell(13, 5).value == "3'BHQ1"
    assert worksheet.cell(14, 6).value == 2


def test_process_attachment_review_confirmations_refreshes_state_between_replies(monkeypatch, tmp_path: Path) -> None:
    from openpyxl import Workbook

    from app.repositories.runtime_store import load_rows, save_rows

    reviewed_path = tmp_path / "mail_reviewed.xlsx"
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    headers = ["引物ID", "引物种类", "引物名称", "引物序列", "3'修饰", "每管OD值"]
    for column, header in enumerate(headers, start=1):
        worksheet.cell(12, column).value = header
    worksheet.cell(13, 1).value = "P1"
    worksheet.cell(13, 3).value = "name1"
    worksheet.cell(13, 4).value = "ATCG"
    workbook.save(reviewed_path)

    emails_path = tmp_path / "emails.db"
    orders_path = tmp_path / "orders.db"
    save_rows(
        emails_path,
        [
            {
                "message_id": "<m1>",
                "from_email": "a@example.com",
                "subject": "附件修正确认",
                "body_content": "请确认修正",
                "is_processed": True,
                "attachment_review_tracking": True,
                "customer_unit": "测试单位",
                "customer_name": "张三",
                "sender_email": "a@example.com",
                "origin_message_id": "<m1>",
                "thread_id": "<m1>",
                "attachment_path": str(reviewed_path),
                "latest_customer_excel_path": str(reviewed_path),
                "status": "awaiting_customer_revision",
            }
        ],
    )
    save_rows(orders_path, [])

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
            return "OK", [b"2 1"]

        def fetch(self, msg_id, _parts):
            bodies = {
                b"1": (
                    "From: A <a@example.com>\r\n"
                    "Subject: Re: 附件修正确认\r\n"
                    "Message-ID: <m2>\r\n"
                    "In-Reply-To: <m1>\r\n"
                    "Date: Wed, 09 Apr 2026 10:00:00 +0800\r\n"
                    "Content-Type: text/plain; charset=utf-8\r\n"
                    "\r\n"
                    "第13行3端修饰改成3'BHQ1\r\n"
                ),
                b"2": (
                    "From: A <a@example.com>\r\n"
                    "Subject: Re: 附件修正确认\r\n"
                    "Message-ID: <m3>\r\n"
                    "In-Reply-To: <m1>\r\n"
                    "Date: Wed, 09 Apr 2026 10:05:00 +0800\r\n"
                    "Content-Type: text/plain; charset=utf-8\r\n"
                    "\r\n"
                    "修改没问题，请继续\r\n"
                ),
            }
            return "OK", [(msg_id, bodies[msg_id].encode("utf-8"))]

        def store(self, msg_id, op, flags):
            return "OK", [b""]

    import_paths: list[Path] = []
    sent: list[dict[str, object]] = []
    monkeypatch.setattr("app.services.email_order_steps.imaplib.IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(
        "app.services.email_order_steps.handle_customer_revision_loop",
        lambda reviewed_mail, matched, logger=None: {
            "intent": "revision_request",
            "patches": [{"row_number": 13, "column_name": "3'修饰", "new_value": "3'BHQ1"}],
        }
        if reviewed_mail.message_id == "<m2>"
        else {"intent": "confirmed_ok", "patches": []},
    )
    monkeypatch.setattr("app.services.email_order_steps.send_reply_with_attachment", lambda **kwargs: sent.append(kwargs))
    monkeypatch.setattr(
        "app.services.email_order_steps._import_excel_via_api",
        lambda session, excel_path, options: import_paths.append(excel_path)
        or ImportResult(production_order_number="Q1", production_order_id=101),
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.export_quote_artifacts_step",
        lambda *args, **kwargs: type(
            "Artifacts",
            (),
            {
                "quote_result": type("QuoteResult", (), {"production_order_number": "Q1"})(),
                "total_amount": "100.00",
                "cleanup_result": type("Cleanup", (), {"cleaned_path": tmp_path / "quote.xlsx"})(),
            },
        )(),
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.resolve_delivery_eta_step",
        lambda *args, **kwargs: DeliveryEtaResult(
            eta_days=5,
            eta_text="3-5自然日",
            category="HPLC",
            total_order_count=1,
            total_bases=20,
            total_od_amount=1.0,
            matched_rule_row=1,
        ),
    )
    monkeypatch.setattr(
        "app.services.email_order_steps.classify_new_order_intent",
        lambda *args, **kwargs: {
            "label": "inquiry",
            "confidence": 0.9,
            "reason": "原始邮件为询价",
            "action": "reply_inquiry_and_set_waiting",
            "source": "test",
        },
    )

    options = type(
        "Options",
        (),
        {
            "email": "nancy@example.com",
            "password": "pwd",
            "imap_host": "imap.example.com",
            "imap_port": 993,
            "smtp_host": "smtp.example.com",
            "smtp_port": 465,
            "folder": "INBOX",
            "todo_folder": "待办邮件",
            "emails_store_path": emails_path,
            "orders_store_path": orders_path,
            "rag_corpus_dir": tmp_path / "rag",
        },
    )()

    processed = process_attachment_review_confirmations(
        session=type("Session", (), {"client": object()})(),
        options=options,
        logger=lambda message: None,
    )

    revised_path = tmp_path / "quote_rev_1.xlsx"
    assert processed == ["Q1"]
    assert import_paths == [revised_path]
    assert sent[0]["reply_mode"] == "attachment_review"
    assert sent[0]["review_attachment_path"] == revised_path
    assert sent[1]["reply_mode"] == "inquiry_confirm"
    rows = load_rows(emails_path)
    tracked = next(row for row in rows if row["message_id"] == "<m1>")
    assert tracked["status"] == "已确认已回复"
    assert tracked["latest_customer_excel_path"] == str(revised_path)
