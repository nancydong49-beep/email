from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from app.adapters.mail.reply_sender import build_reply_message, compose_reply
from app.domain.models.mail import InlineImage, MailAttachment


def test_compose_reply_direct_synthesis_attaches_original_excel_only(tmp_path: Path) -> None:
    original_attachment = tmp_path / "original.xlsx"
    original_attachment.write_text("o", encoding="utf-8")
    quote_attachment = tmp_path / "quote.xlsx"
    quote_attachment.write_text("q", encoding="utf-8")
    quote_snapshot = tmp_path / "quote_snapshot.png"
    quote_snapshot.write_bytes(b"\x89PNG\r\n\x1a\nfakepng")
    original = MailAttachment(
        sender="Alice <alice@example.com>",
        sender_email="alice@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-03-30 10:00:00",
        msg_uid="1",
        local_path=original_attachment,
        body_text="原始正文",
    )

    result = compose_reply(
        original=original,
        original_attachment_path=original_attachment,
        order_no="Q123",
        customer_unit="测试单位",
        customer_name="张三",
        total_amount="100.00",
        eta_days=4,
        reply_mode="direct_synthesis",
        quote_attachment_path=quote_attachment,
        quote_snapshot_path=quote_snapshot,
        reply_to_email="sales@example.com",
    )

    assert result.subject.startswith("Q123+测试单位-张三老师引物合成订单-")
    assert result.attachments == [(original_attachment, "Q123+张三.xlsx")]
    assert "订单号:Q123" in result.body_text
    assert "发件人：Alice <alice@example.com>" in result.body_text
    assert "收件人：sales@example.com" in result.body_text
    assert "主 题：报价确认" in result.body_text
    assert "原始正文" in result.body_text
    assert "发件人：Alice &lt;alice@example.com&gt;" in result.html_body
    assert 'cid:quote_cleaned_snapshot' in result.html_body
    assert result.inline_images[0].content_id == "quote_cleaned_snapshot"


def test_build_reply_message_sets_reply_headers(tmp_path: Path) -> None:
    original_attachment = tmp_path / "origin.xlsx"
    original_attachment.write_text("o", encoding="utf-8")
    original = MailAttachment(
        sender="Alice <alice@example.com>",
        sender_email="alice@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-03-30 10:00:00",
        msg_uid="1",
        local_path=original_attachment,
        body_text="原始正文",
        references="<r0>",
    )
    composition = compose_reply(
        original=original,
        original_attachment_path=original_attachment,
        order_no="Q123",
        customer_unit="测试单位",
        customer_name="张三",
        total_amount="100.00",
        eta_days=4,
        reply_mode="inquiry_confirm",
        reply_to_email="sender@example.com",
    )

    message = build_reply_message(
        "sender@example.com",
        original,
        composition,
        cc_emails=["liye@dynegene.com", "muwei@dynegene.com"],
    )

    assert message["To"] == "alice@example.com"
    assert message["Subject"].startswith("Q123+测试单位-张三老师引物合成订单-")
    assert message["Date"]
    assert message["Message-ID"]
    assert message["In-Reply-To"] == "<m1>"
    assert "<r0> <m1>" in message["References"]
    assert message["Cc"] == "liye@dynegene.com, muwei@dynegene.com"
    assert message.get_body(preferencelist=("html",)) is not None
    attachments = list(message.iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_filename() == "Q123+张三.xlsx"


def test_compose_reply_uses_eta_rule_text_and_upper_bound_date_before_20(tmp_path: Path) -> None:
    original = MailAttachment(
        sender="Alice <alice@example.com>",
        sender_email="alice@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-03-30 10:00:00",
        msg_uid="1",
        local_path=tmp_path / "origin.xlsx",
        body_text="原始正文",
    )

    result = compose_reply(
        original=original,
        original_attachment_path=tmp_path / "origin.xlsx",
        order_no="Q123",
        customer_unit="测试单位",
        customer_name="张三",
        total_amount="100.00",
        eta_days=5,
        eta_display_text="3-5自然日",
        reply_mode="inquiry_confirm",
        reply_to_email="sender@example.com",
        now=datetime(2026, 4, 10, 19, 59),
    )

    assert "订单全部完成预计3-5自然日，预计4月15日内安排发出。" in result.body_text


def test_compose_reply_eta_date_starts_next_day_after_20(tmp_path: Path) -> None:
    original = MailAttachment(
        sender="Alice <alice@example.com>",
        sender_email="alice@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-03-30 10:00:00",
        msg_uid="1",
        local_path=tmp_path / "origin.xlsx",
        body_text="原始正文",
    )

    result = compose_reply(
        original=original,
        original_attachment_path=tmp_path / "origin.xlsx",
        order_no="Q123",
        customer_unit="测试单位",
        customer_name="张三",
        total_amount="100.00",
        eta_days=5,
        eta_display_text="3-5自然日",
        reply_mode="direct_synthesis",
        quote_attachment_path=tmp_path / "quote.xlsx",
        reply_to_email="sender@example.com",
        now=datetime(2026, 4, 10, 20, 0),
    )

    assert "订单全部完成预计3-5自然日，预计4月16日内安排发出。" in result.body_text


def test_compose_reply_raises_when_subject_fields_missing(tmp_path: Path) -> None:
    original = MailAttachment(
        sender="Alice <alice@example.com>",
        sender_email="alice@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-03-30 10:00:00",
        msg_uid="1",
        local_path=tmp_path / "origin.xlsx",
        body_text="原始正文",
    )

    with pytest.raises(RuntimeError, match="回复邮件主题缺少关键字段"):
        compose_reply(
            original=original,
            original_attachment_path=tmp_path / "missing.xlsx",
            order_no="Q123",
            customer_unit="",
            customer_name="张三",
            total_amount="100.00",
            eta_days=4,
            reply_mode="inquiry_confirm",
            reply_to_email="sender@example.com",
        )


def test_compose_reply_attachment_review_attaches_fixed_excel(tmp_path: Path) -> None:
    original = MailAttachment(
        sender="Alice <alice@example.com>",
        sender_email="alice@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-03-30 10:00:00",
        msg_uid="1",
        local_path=tmp_path / "origin.xlsx",
        body_text="原始正文",
    )
    review_attachment = tmp_path / "订购单_reviewed.xlsx"
    review_attachment.write_text("fixed", encoding="utf-8")

    result = compose_reply(
        original=original,
        original_attachment_path=tmp_path / "missing.xlsx",
        order_no=None,
        customer_unit="测试单位",
        customer_name="张三",
        total_amount="",
        eta_days=0,
        reply_mode="attachment_review",
        review_attachment_path=review_attachment,
        review_summary_lines=["第13行 5'修饰：5'FAM -> 5'6-FAM"],
        reply_to_email="sender@example.com",
    )

    assert result.subject.startswith("附件修正确认+测试单位-张三老师引物订购表-")
    assert result.attachments == [(review_attachment, "订购单_修正建议.xlsx")]
    assert "请您确认上述修改是否正确" in result.body_text
    assert "第13行 5'修饰：5'FAM -> 5'6-FAM" in result.body_text


def test_compose_reply_keeps_original_html_inline_images(tmp_path: Path) -> None:
    original_attachment = tmp_path / "origin.xlsx"
    original_attachment.write_text("o", encoding="utf-8")
    original = MailAttachment(
        sender="Alice <alice@example.com>",
        sender_email="alice@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-03-30 10:00:00",
        msg_uid="1",
        local_path=original_attachment,
        body_text="原始正文",
        body_html='<html><body><p>原始正文</p><img src="cid:image001"></body></html>',
        inline_images=[
            InlineImage(
                content_id="<image001>",
                mime_type="image/png",
                data=b"png-bytes",
                filename="quoted.png",
            )
        ],
    )

    result = compose_reply(
        original=original,
        original_attachment_path=original_attachment,
        order_no="Q123",
        customer_unit="测试单位",
        customer_name="张三",
        total_amount="100.00",
        eta_days=4,
        reply_mode="direct_synthesis",
        reply_to_email="sales@example.com",
    )

    assert "HTML 正文中的引用内容" in result.body_text
    assert 'src="cid:image001"' in result.html_body
    assert len(result.inline_images) == 1
    assert result.inline_images[0].content_id == "image001"


def test_build_reply_message_attaches_original_inline_images_to_html(tmp_path: Path) -> None:
    original_attachment = tmp_path / "origin.xlsx"
    original_attachment.write_text("o", encoding="utf-8")
    original = MailAttachment(
        sender="Alice <alice@example.com>",
        sender_email="alice@example.com",
        subject="报价确认",
        message_id="<m1>",
        date="2026-03-30 10:00:00",
        msg_uid="1",
        local_path=original_attachment,
        body_text="原始正文",
        body_html='<html><body><p>原始正文</p><img src="cid:image001"></body></html>',
        inline_images=[
            InlineImage(
                content_id="image001",
                mime_type="image/png",
                data=b"png-bytes",
                filename="quoted.png",
            )
        ],
    )
    composition = compose_reply(
        original=original,
        original_attachment_path=original_attachment,
        order_no="Q123",
        customer_unit="测试单位",
        customer_name="张三",
        total_amount="100.00",
        eta_days=4,
        reply_mode="direct_synthesis",
        reply_to_email="sender@example.com",
    )

    message = build_reply_message("sender@example.com", original, composition)

    html_part = message.get_body(preferencelist=("html",))
    assert html_part is not None
    assert 'src="cid:image001"' in html_part.get_content()
    related_parts = list(message.walk())
    assert any(part.get_content_type() == "image/png" for part in related_parts)
    assert any(part.get("Content-ID") == "<image001>" for part in related_parts)


def test_compose_reply_confirm_started_does_not_duplicate_quote_snapshot_in_current_body(tmp_path: Path) -> None:
    original_attachment = tmp_path / "origin.xlsx"
    original_attachment.write_text("o", encoding="utf-8")
    quote_snapshot = tmp_path / "quote_snapshot.png"
    quote_snapshot.write_bytes(b"\x89PNG\r\n\x1a\nfakepng")
    original = MailAttachment(
        sender="Alice <alice@example.com>",
        sender_email="alice@example.com",
        subject="确认下单",
        message_id="<m1>",
        date="2026-03-30 10:00:00",
        msg_uid="1",
        local_path=original_attachment,
        body_text="原始正文",
    )

    result = compose_reply(
        original=original,
        original_attachment_path=original_attachment,
        order_no="Q123",
        customer_unit="测试单位",
        customer_name="张三",
        total_amount="100.00",
        eta_days=4,
        reply_mode="confirm_started",
        quote_snapshot_path=quote_snapshot,
        reply_to_email="sender@example.com",
    )

    assert 'cid:quote_cleaned_snapshot' not in result.html_body
    assert not any(item.content_id == "quote_cleaned_snapshot" for item in result.inline_images)
