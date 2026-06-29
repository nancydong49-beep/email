from __future__ import annotations

import imaplib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from app.adapters.mail.imap_download import encode_imap_mailbox, fetch_unread_raw_messages, parse_raw_mail_attachment
from app.adapters.mail.imap_download import move_mail_to_todo
from app.adapters.mail.reply_sender import send_reply_with_attachment
from app.domain.models.mail import MailAttachment
from app.repositories.runtime_store import (
    is_email_processed,
    load_rows,
    mark_email_moved_to_todo,
    update_email_processed,
    update_order_status,
    upsert_email_row,
    upsert_order_row,
)
from app.services.intent_classifier import has_customer_confirmation_intent, has_negative_or_delay_intent
from app.services.customer_policy import resolve_internal_cc_emails
from app.utils.normalizers import norm_email


Logger = Callable[[str], None]
PRIMER_PROCESSING_FAILURE_FOLDER = "引探待处理"


def _resolve_quote_snapshot_path(order_row: dict) -> Path | None:
    raw = str(order_row.get("quote_snapshot_path", "")).strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.exists() else None


def _build_last_sent_mail(order_row: dict) -> MailAttachment | None:
    subject = str(order_row.get("last_sent_subject", "")).strip()
    body_text = str(order_row.get("last_sent_body_text", "")).strip()
    body_html = str(order_row.get("last_sent_body_html", "")).strip()
    sent_at = str(order_row.get("last_sent_at", "")).strip()
    from_email = str(order_row.get("last_sender_email", "")).strip()
    if not subject or not (body_text or body_html):
        return None
    sender_email = from_email or "oligo@dynegene.com"
    return MailAttachment(
        sender=sender_email,
        sender_email=sender_email,
        subject=subject,
        message_id="",
        date=sent_at,
        msg_uid="",
        local_path=Path(""),
        body_text=body_text,
        body_html=body_html,
    )


@dataclass
class FollowupConfirmationOptions:
    email_addr: str
    email_password: str
    imap_host: str
    imap_port: int
    folder: str
    smtp_host: str
    smtp_port: int
    orders_store_path: Path
    emails_store_path: Path
    eta_days: int
    todo_folder: str


def move_followup_mail_to_todo_unread(
    *,
    options: FollowupConfirmationOptions,
    msg_uid: bytes,
    message_id: str,
    related_order_no: str,
    reason: str,
) -> None:
    move_mail_to_todo(
        email_addr=options.email_addr,
        email_password=options.email_password,
        imap_host=options.imap_host,
        imap_port=options.imap_port,
        folder=options.folder,
        msg_uid=msg_uid.decode(errors="ignore"),
        todo_folder=PRIMER_PROCESSING_FAILURE_FOLDER,
        message_id=message_id,
    )
    mark_email_moved_to_todo(
        options.emails_store_path,
        message_id=message_id,
        reason=reason,
        todo_folder=PRIMER_PROCESSING_FAILURE_FOLDER,
        related_order_no=related_order_no,
    )
    update_email_processed(
        options.emails_store_path,
        message_id=message_id,
        is_processed=False,
        related_order_no=related_order_no,
    )


def pick_waiting_order_for_mail(
    orders: list[dict],
    sender_email: str,
    subject: str,
    in_reply_to: str = "",
    references: str = "",
) -> Optional[dict]:
    target_email = norm_email(sender_email)
    candidates = [
        order
        for order in orders
        if norm_email(str(order.get("customer_email", ""))) == target_email and str(order.get("status", "")).strip() == "待确定"
    ]
    if not candidates:
        return None

    thread_text = f"{in_reply_to} {references}".strip()
    if thread_text:
        for order in candidates:
            source_message_id = str(order.get("source_message_id", "")).strip()
            if source_message_id and source_message_id in thread_text:
                return order

    normalized_subject = (subject or "").strip()
    if normalized_subject:
        for order in candidates:
            order_no = str(order.get("order_no", "")).strip()
            if order_no and order_no in normalized_subject:
                return order
    return None


def process_followup_confirmations(options: FollowupConfirmationOptions, logger: Logger) -> list[str]:
    orders = load_rows(options.orders_store_path)
    waiting_orders = [order for order in orders if str(order.get("status", "")).strip() == "待确定"]
    if not waiting_orders:
        return []

    to_confirm_order_numbers: list[str] = []
    try:
        with imaplib.IMAP4_SSL(options.imap_host, options.imap_port) as mail:
            mail.login(options.email_addr, options.email_password)
            status, _ = mail.select(encode_imap_mailbox(options.folder))
            if status != "OK":
                return []
            unread_messages = fetch_unread_raw_messages(mail)
            logger(f"Step0扫描到未读邮件数: {len(unread_messages)}")

            for msg_id, raw in unread_messages:
                follow_mail = parse_raw_mail_attachment(raw, msg_id)
                subject = follow_mail.subject
                sender_email = follow_mail.sender_email
                message_id = follow_mail.message_id
                in_reply_to = follow_mail.in_reply_to
                references = follow_mail.references
                body_text = follow_mail.body_text

                if is_email_processed(options.emails_store_path, message_id):
                    mail.store(msg_id, "+FLAGS", "\\Seen")
                    continue

                matched_order = pick_waiting_order_for_mail(
                    waiting_orders,
                    sender_email=sender_email,
                    subject=subject,
                    in_reply_to=in_reply_to,
                    references=references,
                )
                if not matched_order:
                    continue

                order_no = str(matched_order.get("order_no", "")).strip() or None
                upsert_email_row(
                    options.emails_store_path,
                    {
                        "message_id": message_id,
                        "from_email": sender_email,
                        "subject": subject,
                        "body_content": body_text,
                        "quoted_history": "",
                        "attachments": [],
                        "cc": [],
                        "in_reply_to": in_reply_to,
                        "references": references,
                        "related_order_no": (order_no or ""),
                        "is_processed": False,
                        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    },
                )

                if has_negative_or_delay_intent(subject, body_text):
                    logger(f"命中待确定订单客户但为否定/延后意图，不处理: {sender_email} | {subject}")
                    mail.store(msg_id, "+FLAGS", "\\Seen")
                    update_email_processed(
                        options.emails_store_path,
                        message_id=message_id,
                        is_processed=True,
                        related_order_no=(order_no or ""),
                    )
                    continue

                total_amount = str(matched_order.get("price", "")).strip() or "0.00"
                eta_days = int(matched_order.get("eta_days") or 0)
                customer_unit = str(matched_order.get("customer_unit", "")).strip()
                customer_name = str(matched_order.get("customer_name", "")).strip()
                salesperson_name = str(matched_order.get("salesperson_name", "")).strip()
                if not order_no or not customer_unit or not customer_name or eta_days <= 0:
                    reason = (
                        "待确定订单关键信息缺失: "
                        f"order_no={order_no or ''} customer_unit={customer_unit or ''} "
                        f"customer_name={customer_name or ''} eta_days={eta_days}"
                    )
                    logger(f"{reason}，移到待办并保留未读")
                    move_followup_mail_to_todo_unread(
                        options=options,
                        msg_uid=msg_id,
                        message_id=message_id,
                        related_order_no=(order_no or ""),
                        reason=reason,
                    )
                    continue
                if not has_customer_confirmation_intent(subject, body_text):
                    logger(f"命中待确定订单但未确认下单，不处理: {sender_email} | {subject}")
                    mail.store(msg_id, "+FLAGS", "\\Seen")
                    update_email_processed(
                        options.emails_store_path,
                        message_id=message_id,
                        is_processed=True,
                        related_order_no=(order_no or ""),
                    )
                    continue

                try:
                    cc_emails = resolve_internal_cc_emails(salesperson_name)
                    if not cc_emails:
                        raise RuntimeError(
                            "未找到有效销售姓名映射，无法生成内部抄送: "
                            f"salesperson_name={salesperson_name or ''}"
                        )
                    sent_record = send_reply_with_attachment(
                        email_addr=options.email_addr,
                        email_password=options.email_password,
                        smtp_host=options.smtp_host,
                        smtp_port=options.smtp_port,
                        original=follow_mail,
                        original_attachment_path=Path(""),
                        order_no=order_no,
                        customer_unit=customer_unit,
                        customer_name=customer_name,
                        total_amount=total_amount,
                        eta_days=eta_days,
                        reply_mode="confirm_started",
                        cc_emails=cc_emails,
                        logger=logger,
                        quoted_mail=_build_last_sent_mail(matched_order),
                    )
                    if sent_record is not None:
                        upsert_order_row(
                            options.orders_store_path,
                            order_no=order_no,
                            price=total_amount,
                            customer_email=sender_email,
                            source_message_id=message_id,
                            status="已下单",
                            eta_days=eta_days,
                            customer_unit=customer_unit,
                            customer_name=customer_name,
                            salesperson_name=salesperson_name,
                            quote_snapshot_path=str(_resolve_quote_snapshot_path(matched_order) or ""),
                            last_sent_subject=getattr(sent_record, "subject", ""),
                            last_sent_at=getattr(sent_record, "sent_at", ""),
                            last_sent_body_text=getattr(sent_record, "body_text", ""),
                            last_sent_body_html=getattr(sent_record, "html_body", ""),
                            last_sender_email=getattr(sent_record, "from_email", ""),
                        )
                except Exception as exc:
                    logger(f"待确定订单确认回信失败，移到待办并保留未读: {exc}")
                    move_followup_mail_to_todo_unread(
                        options=options,
                        msg_uid=msg_id,
                        message_id=message_id,
                        related_order_no=(order_no or ""),
                        reason=f"待确定订单确认回信失败: {exc}",
                    )
                    continue
                mail.store(msg_id, "+FLAGS", "\\Seen")
                update_email_processed(
                    options.emails_store_path,
                    message_id=message_id,
                    is_processed=True,
                    related_order_no=(order_no or ""),
                )
                if order_no:
                    update_order_status(options.orders_store_path, order_no=order_no, status="已下单")
                    to_confirm_order_numbers.append(order_no)
                    logger(f"状态=已下单，已处理确认邮件: 发件人[{sender_email}] 订单[{order_no}]")
                else:
                    logger(f"已处理确认邮件但未识别订单号: 发件人[{sender_email}]")
    except imaplib.IMAP4.error as exc:
        logger(f"待确定订单确认邮件扫描失败，跳过本轮: {exc}")
        return []
    return to_confirm_order_numbers
