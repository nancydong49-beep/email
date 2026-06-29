from __future__ import annotations

import mimetypes
import re
import smtplib
import base64
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid, parseaddr, parsedate_to_datetime
from html import escape
from pathlib import Path
from typing import Callable, Optional

from app.domain.models.mail import InlineImage, MailAttachment


Logger = Callable[[str], None]


@dataclass
class ReplyComposition:
    subject: str
    body_text: str
    html_body: str
    attachments: list[tuple[Path, str]]
    inline_images: list[InlineImage]


@dataclass
class SentReplyRecord:
    subject: str
    body_text: str
    html_body: str
    sent_at: str
    from_email: str
    to_email: str


def sanitize_header_value(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").strip()


def format_mail_display(name: str, email_addr: str) -> str:
    clean_name = sanitize_header_value(name or "")
    clean_addr = sanitize_header_value(email_addr or "")
    if clean_name and clean_addr:
        return f"{clean_name} <{clean_addr}>"
    return clean_name or clean_addr


def format_mail_datetime(value: str) -> str:
    raw = sanitize_header_value(value or "")
    if not raw:
        now = datetime.now()
        return f"{now.year}年{now.month}月{now.day}日 {now:%H:%M}"

    parsed: datetime | None = None
    try:
        parsed = parsedate_to_datetime(raw)
    except Exception:
        parsed = None

    if parsed is None:
        try:
            parsed = datetime.fromisoformat(raw)
        except Exception:
            parsed = None

    if parsed is None:
        return raw
    return f"{parsed.year}年{parsed.month}月{parsed.day}日 {parsed:%H:%M}"


def format_reply_subject(order_no: Optional[str], customer_unit: str, customer_name: str) -> str:
    order_text = sanitize_header_value(str(order_no or "").strip())
    unit_text = sanitize_header_value(customer_unit or "")
    teacher_name = sanitize_header_value(customer_name or "")
    missing = [label for label, value in [("order_no", order_text), ("customer_unit", unit_text), ("customer_name", teacher_name)] if not value]
    if missing:
        raise RuntimeError(f"回复邮件主题缺少关键字段: {', '.join(missing)}")
    if not teacher_name.endswith("老师"):
        teacher_name = f"{teacher_name}老师"
    current_date = datetime.now().strftime("%Y.%m.%d")
    return f"{order_text}+{unit_text}-{teacher_name}引物合成订单-{current_date}"


def format_attachment_review_subject(customer_unit: str, customer_name: str) -> str:
    unit_text = sanitize_header_value(customer_unit or "")
    teacher_name = sanitize_header_value(customer_name or "")
    missing = [label for label, value in [("customer_unit", unit_text), ("customer_name", teacher_name)] if not value]
    if missing:
        raise RuntimeError(f"修正确认邮件主题缺少关键字段: {', '.join(missing)}")
    if not teacher_name.endswith("老师"):
        teacher_name = f"{teacher_name}老师"
    current_date = datetime.now().strftime("%Y.%m.%d")
    return f"附件修正确认+{unit_text}-{teacher_name}引物订购表-{current_date}"


def build_plain_quote_block(original: MailAttachment, reply_to_email: str) -> str:
    sender_name, sender_addr = parseaddr(original.sender or "")
    sender_name = sender_name or original.sender_email
    sender_addr = sender_addr or original.sender_email
    sender_text = format_mail_display(sender_name, sender_addr)
    receiver_name, receiver_addr = parseaddr(reply_to_email or "")
    receiver_text = format_mail_display(receiver_name, receiver_addr)
    date_text = format_mail_datetime(original.date)
    subject_text = sanitize_header_value(original.subject or "")
    quoted_body = (original.body_text or "").rstrip() or "（原邮件正文为空）"
    if original.inline_images or re.search(r"<img\b", original.body_html or "", flags=re.IGNORECASE):
        quoted_body = quoted_body.rstrip() + "\n\n（原邮件包含图片，请查看 HTML 正文中的引用内容）"

    return (
        "------------------------------------------------------------\n\n"
        f"发件人：{sender_text}\n"
        f"发送时间：{date_text}\n"
        f"收件人：{receiver_text}\n"
        f"主 题：{subject_text}\n\n"
        f"{quoted_body}\n"
    )


def _normalize_cid(value: str) -> str:
    text = sanitize_header_value(value or "")
    if text.startswith("<") and text.endswith(">"):
        text = text[1:-1].strip()
    if text.lower().startswith("cid:"):
        text = text[4:].strip()
    return text


def _sanitize_quoted_html(value: str) -> str:
    html = value.strip()
    if not html:
        return ""
    html = re.sub(r"(?is)<!doctype[^>]*>", "", html)
    html = re.sub(r"(?is)<(script|iframe|object|embed)[^>]*>.*?</\1>", "", html)
    body_match = re.search(r"(?is)<body[^>]*>(.*)</body>", html)
    if body_match:
        html = body_match.group(1).strip()
    return html.strip()


def _normalize_inline_image_refs(quoted_html: str, inline_images: list[InlineImage]) -> tuple[str, list[InlineImage]]:
    if not quoted_html or not inline_images:
        return quoted_html, []
    normalized: list[InlineImage] = []
    for item in inline_images:
        cid = _normalize_cid(item.content_id)
        if not cid:
            continue
        normalized.append(
            InlineImage(
                content_id=cid,
                mime_type=item.mime_type,
                data=item.data,
                filename=item.filename,
            )
        )
    if not normalized:
        return quoted_html, []
    for item in normalized:
        quoted_html = re.sub(
            rf"cid:\s*<?{re.escape(item.content_id)}>?",
            f"cid:{item.content_id}",
            quoted_html,
            flags=re.IGNORECASE,
        )
    return quoted_html, normalized


def build_html_quote_block(original: MailAttachment, reply_to_email: str) -> tuple[str, list[InlineImage]]:
    sender_name, sender_addr = parseaddr(original.sender or "")
    sender_name = sender_name or original.sender_email
    sender_addr = sender_addr or original.sender_email
    sender_text = format_mail_display(sender_name, sender_addr)
    receiver_name, receiver_addr = parseaddr(reply_to_email or "")
    receiver_text = format_mail_display(receiver_name, receiver_addr)
    date_text = format_mail_datetime(original.date)
    subject_text = sanitize_header_value(original.subject or "")
    quoted_body = (original.body_text or "").rstrip() or "（原邮件正文为空）"
    quoted_html = _sanitize_quoted_html(original.body_html or "")
    if not quoted_html:
        quoted_html = escape(quoted_body).replace("\n", "<br>")
        normalized_inline_images: list[InlineImage] = []
    else:
        quoted_html, normalized_inline_images = _normalize_inline_image_refs(quoted_html, original.inline_images)

    return (
        '<div style="margin-top:24px;">'
        '<div style="margin:12px 0 18px 0;color:#333;">'
        "------------------------------------------------------------"
        "</div>"
        '<div style="color:#222;line-height:1.9;">'
        f"<div>发件人：{escape(sender_text)}</div>"
        f"<div>发送时间：{escape(date_text)}</div>"
        f"<div>收件人：{escape(receiver_text)}</div>"
        f"<div>主 题：{escape(subject_text)}</div>"
        "</div>"
        f'<div style="margin-top:20px;line-height:1.9;white-space:normal;">{quoted_html}</div>'
        "</div>",
        normalized_inline_images,
    )


def format_original_attachment_filename(order_no: Optional[str], customer_name: str, source_path: Path) -> str:
    order_text = sanitize_header_value(str(order_no or "").strip())
    customer_text = sanitize_header_value(customer_name or "")
    missing = [label for label, value in [("order_no", order_text), ("customer_name", customer_text)] if not value]
    if missing:
        raise RuntimeError(f"回复邮件附件名缺少关键字段: {', '.join(missing)}")
    suffix = source_path.suffix or ".xlsx"
    return f"{order_text}+{customer_text}{suffix}"


def format_review_attachment_filename(source_path: Path) -> str:
    suffix = source_path.suffix or ".xlsx"
    base_name = source_path.stem
    base_name = re_sub_filename_suffix(base_name)
    return f"{base_name}_修正建议{suffix}"


def re_sub_filename_suffix(value: str) -> str:
    text = sanitize_header_value(value)
    text = text.removesuffix("_reviewed_reviewed")
    text = text.removesuffix("_reviewed")
    return text


def _eta_period_text(eta_days: int, eta_display_text: Optional[str]) -> str:
    display_text = sanitize_header_value(str(eta_display_text or ""))
    if display_text:
        return display_text if "自然日" in display_text else f"{display_text}自然日"
    return f"{eta_days}个自然日"


def _eta_upper_days(eta_days: int, eta_display_text: Optional[str]) -> int:
    display_text = sanitize_header_value(str(eta_display_text or ""))
    numbers = [int(item) for item in re.findall(r"\d+", display_text)]
    if numbers:
        return max(numbers)
    return int(eta_days)


def _eta_start_date(now: datetime) -> datetime:
    if now.hour >= 20:
        return now + timedelta(days=1)
    return now


def _eta_send_date_text(eta_days: int, eta_display_text: Optional[str], now: Optional[datetime] = None) -> str:
    current_time = now or datetime.now()
    start_date = _eta_start_date(current_time)
    eta_date = start_date + timedelta(days=_eta_upper_days(eta_days, eta_display_text))
    return f"{eta_date.month}月{eta_date.day}日"


def _build_quote_snapshot_inline_image(snapshot_path: Path | None) -> InlineImage | None:
    if not snapshot_path or not snapshot_path.exists():
        return None
    guessed, _ = mimetypes.guess_type(str(snapshot_path))
    if not guessed or not guessed.startswith("image/"):
        return None
    try:
        data = snapshot_path.read_bytes()
    except Exception:
        return None
    return InlineImage(
        content_id="quote_cleaned_snapshot",
        mime_type=guessed,
        data=data,
        filename=snapshot_path.name,
    )


def _self_contained_html(html_body: str, inline_images: list[InlineImage]) -> str:
    result = html_body
    for image in inline_images:
        if not image.mime_type or not image.data:
            continue
        encoded = base64.b64encode(image.data).decode("ascii")
        data_uri = f"data:{image.mime_type};base64,{encoded}"
        result = re.sub(
            rf"cid:\s*<?{re.escape(image.content_id)}>?",
            data_uri,
            result,
            flags=re.IGNORECASE,
        )
    return result


def compose_reply(
    original: MailAttachment,
    original_attachment_path: Path,
    order_no: Optional[str],
    customer_unit: str,
    customer_name: str,
    total_amount: str,
    eta_days: int,
    reply_mode: str,
    eta_display_text: Optional[str] = None,
    quote_attachment_path: Optional[Path] = None,
    quote_snapshot_path: Optional[Path] = None,
    review_attachment_path: Optional[Path] = None,
    review_summary_lines: Optional[list[str]] = None,
    reply_to_email: str = "",
    now: Optional[datetime] = None,
    quoted_mail: MailAttachment | None = None,
) -> ReplyComposition:
    _ = original_attachment_path
    _ = quote_attachment_path
    final_order = str(order_no or "").strip()
    eta_period = _eta_period_text(eta_days, eta_display_text)
    eta_text = _eta_send_date_text(eta_days, eta_display_text, now=now)
    '''
    邮件回复模板
    '''
    if reply_mode == "confirm_started":
        body_text = (
            "老师：\n"
            f"您的订单{final_order}已开始安排合成，请知悉。\n"
            "注：项目进展可通过发送此邮箱（oligo@dynegene.com）询问。\n"
        )
        html_body = (
            "<html><body>"
            f"<p>老师：<br>您的订单{escape(final_order)}已开始安排合成，请知悉。<br>"
            "注：项目进展可通过发送此邮箱（oligo@dynegene.com）询问。</p>"
            "</body></html>"
        )
    elif reply_mode == "inquiry_confirm":
        body_text = (
            "尊敬的老师：\n"
            "您好！\n"
            "您需要合成的目的引物属于常规序列，具体的报价及周期见下表：\n"
            "如需合成，请回复邮件“确认下单”，收到您的确认邮件后我将第一时间为您安排订单。\n"
            f"订单号:{final_order}\n"
            f"该订单总价为：¥{total_amount}（本单将为您免费附送MSTP报告)\n"
            f"订单全部完成预计{eta_period}，预计{eta_text}内安排发出。\n"
        )
        html_body = (
            "<html><body>"
            "<p>尊敬的老师：<br>您好！<br>"
            "您需要合成的目的引物属于常规序列，具体的报价及周期见下表：<br>"
            "如需合成，请回复邮件“确认下单”，收到您的确认邮件后我将第一时间为您安排订单。<br>"
            f"订单号:{escape(final_order)}<br>"
            f"该订单总价为：<span style=\"background-color: yellow;\">¥{escape(total_amount)}</span>"
            "（本单将为您免费附送MSTP报告)<br>"
            f"订单全部完成预计{escape(eta_period)}，预计{eta_text}内安排发出。<br><br>"
            "</p>"
            "</body></html>"
        )
    elif reply_mode == "direct_synthesis":
        body_text = (
            "尊敬的老师：\n"
            "您好！\n"
            f"订单号:{final_order}（本单将为您免费附送MSTP报告)\n"
            f"该订单总价为：¥{total_amount}\n"
            f"订单全部完成预计{eta_period}，预计{eta_text}内安排发出。\n\n"
            f"您的引物订单({final_order})已安排合成，请知悉，谢谢！\n"
        )
        html_body = (
            "<html><body>"
            "<p>尊敬的老师：<br>您好！<br>"
            f"订单号:{escape(final_order)}（本单将为您免费附送MSTP报告)<br>"
            f"该订单总价为：<span style=\"background-color: yellow;\">¥{escape(total_amount)}</span><br>"
            f"订单全部完成预计{escape(eta_period)}，预计{eta_text}内安排发出。<br><br>"
            f"您的引物订单({escape(final_order)})已安排合成，请知悉，谢谢！<br><br>"
            "</p>"
            "</body></html>"
        )
    elif reply_mode == "attachment_review":
        summary_lines = [str(item).strip() for item in (review_summary_lines or []) if str(item).strip()]
        summary_text = "\n".join(f"{index}. {line}" for index, line in enumerate(summary_lines, start=1)) or "1. 已按系统报错对附件内容进行了修正"
        summary_html = "<br>".join(
            f"{index}. {escape(line)}" for index, line in enumerate(summary_lines, start=1)
        ) or "1. 已按系统报错对附件内容进行了修正"
        body_text = (
            "尊敬的老师：\n"
            "您好！\n"
            "系统识别到原始订购单存在格式问题。我们已根据系统报错对附件内容进行了修正，修正后的文件已随邮件附上。\n"
            "本次修正内容如下：\n"
            f"{summary_text}\n"
            "请您确认上述修改是否正确；如果正确，请直接回复邮件确认，我们再继续后续处理。\n"
        )
        html_body = (
            "<html><body>"
            "<p>尊敬的老师：<br>您好！<br>"
            "系统识别到原始订购单存在格式问题。我们已根据系统报错对附件内容进行了修正，修正后的文件已随邮件附上。<br>"
            "本次修正内容如下：<br>"
            f"{summary_html}<br>"
            "请您确认上述修改是否正确；如果正确，请直接回复邮件确认，我们再继续后续处理。"
            "</p>"
            "</body></html>"
        )
    else:
        raise ValueError(f"unsupported reply_mode: {reply_mode}")

    attachments: list[tuple[Path, str]] = []
    inline_images: list[InlineImage] = []
    if reply_mode == "direct_synthesis" or reply_mode == "inquiry_confirm":
        if original_attachment_path and original_attachment_path.exists():
            attachments.append(
                (
                    original_attachment_path,
                    format_original_attachment_filename(final_order, customer_name, original_attachment_path),
                )
            )
    elif reply_mode == "attachment_review":
        if review_attachment_path and review_attachment_path.exists():
            attachments.append((review_attachment_path, format_review_attachment_filename(review_attachment_path)))

    if reply_mode == "attachment_review":
        subject = format_attachment_review_subject(customer_unit, customer_name)
    else:
        subject = format_reply_subject(final_order, customer_unit, customer_name)
    quote_source = quoted_mail or original
    quote_block_text = build_plain_quote_block(quote_source, reply_to_email)
    body_text = body_text.rstrip() + "\n\n" + quote_block_text
    html_quote_block, inline_images = build_html_quote_block(quote_source, reply_to_email)
    quote_snapshot = _build_quote_snapshot_inline_image(quote_snapshot_path)
    if quote_snapshot is not None and reply_mode in {"direct_synthesis", "inquiry_confirm"}:
        html_body = html_body.replace(
            "</p></body></html>",
            '<br><img src="cid:quote_cleaned_snapshot" alt="报价单截图" '
            'style="display:block;max-width:100%;height:auto;border:1px solid #d9dde6;border-radius:6px;"></p></body></html>',
        )
        inline_images = [quote_snapshot, *inline_images]
    html_body = (
        html_body.replace("</body></html>", "")
        + html_quote_block
        + "</body></html>"
    )
    return ReplyComposition(
        subject=subject,
        body_text=body_text,
        html_body=html_body,
        attachments=attachments,
        inline_images=inline_images,
    )


def build_reply_message(
    email_addr: str,
    original: MailAttachment,
    composition: ReplyComposition,
    cc_emails: Optional[list[str]] = None,
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sanitize_header_value(email_addr)
    message["To"] = sanitize_header_value(original.sender_email)
    normalized_cc = [sanitize_header_value(item) for item in (cc_emails or []) if sanitize_header_value(item)]
    if normalized_cc:
        message["Cc"] = ", ".join(normalized_cc)
    message["Subject"] = sanitize_header_value(composition.subject)
    message["Date"] = format_datetime(datetime.now().astimezone())
    message["Message-ID"] = make_msgid()
    clean_mid = sanitize_header_value(original.message_id or "")
    refs = sanitize_header_value(original.references or "")
    if clean_mid:
        message["In-Reply-To"] = clean_mid
    message["References"] = f"{refs} {clean_mid}".strip() if refs else clean_mid

    message.set_content(composition.body_text, charset="utf-8")
    message.add_alternative(composition.html_body, subtype="html", charset="utf-8")
    html_part = message.get_body(preferencelist=("html",))
    if html_part is not None:
        for image in composition.inline_images:
            maintype, _, subtype = image.mime_type.partition("/")
            if maintype != "image" or not subtype:
                continue
            html_part.add_related(
                image.data,
                maintype=maintype,
                subtype=subtype,
                cid=f"<{image.content_id}>",
                filename=image.filename or None,
                disposition="inline",
            )

    # 添加附件
    for path, attachment_name in composition.attachments:
        with open(path, "rb") as handle:
            data = handle.read()
        guessed, _ = mimetypes.guess_type(str(path))
        if guessed:
            maintype, subtype = guessed.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"
        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=attachment_name)
    return message


def send_reply_with_attachment(
    email_addr: str,
    email_password: str,
    smtp_host: str,
    smtp_port: int,
    original: MailAttachment,
    original_attachment_path: Path,
    order_no: Optional[str],
    customer_unit: str,
    customer_name: str,
    total_amount: str,
    eta_days: int,
    reply_mode: str,
    eta_display_text: Optional[str] = None,
    quote_attachment_path: Optional[Path] = None,
    quote_snapshot_path: Optional[Path] = None,
    review_attachment_path: Optional[Path] = None,
    review_summary_lines: Optional[list[str]] = None,
    cc_emails: Optional[list[str]] = None,
    logger: Logger | None = None,
    quoted_mail: MailAttachment | None = None,
) -> SentReplyRecord:
    composition = compose_reply(
        original=original,
        original_attachment_path=original_attachment_path,
        order_no=order_no,
        customer_unit=customer_unit,
        customer_name=customer_name,
        total_amount=total_amount,
        eta_days=eta_days,
        reply_mode=reply_mode,
        eta_display_text=eta_display_text,
        quote_attachment_path=quote_attachment_path,
        quote_snapshot_path=quote_snapshot_path,
        review_attachment_path=review_attachment_path,
        review_summary_lines=review_summary_lines,
        reply_to_email=email_addr,
        quoted_mail=quoted_mail,
    )
    message = build_reply_message(
        email_addr=email_addr,
        original=original,
        composition=composition,
        cc_emails=cc_emails,
    )
    with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30) as server:
        server.login(email_addr, email_password)
        server.send_message(message)
    if logger is not None:
        if cc_emails:
            logger(f"回复邮件已发送给: {original.sender_email}；抄送: {', '.join(cc_emails)}")
        else:
            logger(f"回复邮件已发送给: {original.sender_email}")
    return SentReplyRecord(
        subject=str(message["Subject"] or ""),
        body_text=composition.body_text,
        html_body=_self_contained_html(composition.html_body, composition.inline_images),
        sent_at=str(message["Date"] or ""),
        from_email=email_addr,
        to_email=original.sender_email,
    )
