from __future__ import annotations

import email
import imaplib
import re
import base64
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import unquote

from app.domain.models.mail import InlineImage, MailAttachment
from app.utils.files import safe_filename, unique_path
from app.utils.mail import decode_mime_words


SnapshotWriter = Callable[[str, list[str]], None]
Logger = Callable[[str], None]


def encode_imap_mailbox(name: str) -> str:
    if not name:
        return name
    if all(0x20 <= ord(ch) <= 0x7E for ch in name):
        return name.replace("&", "&-")

    out: list[str] = []
    buf: list[str] = []

    def flush_buf() -> None:
        if not buf:
            return
        raw = "".join(buf).encode("utf-16-be")
        b64 = base64.b64encode(raw).decode("ascii").rstrip("=").replace("/", ",")
        out.append("&" + b64 + "-")
        buf.clear()

    for ch in name:
        code = ord(ch)
        if 0x20 <= code <= 0x7E:
            flush_buf()
            out.append("&-" if ch == "&" else ch)
        else:
            buf.append(ch)
    flush_buf()
    return "".join(out)


def _decode_part_text(part: email.message.Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _normalize_content_id(value: str) -> str:
    text = (value or "").strip()
    if text.startswith("<") and text.endswith(">"):
        text = text[1:-1].strip()
    if text.lower().startswith("cid:"):
        text = text[4:].strip()
    return text


def extract_mail_content(msg: email.message.Message) -> tuple[str, str, list[InlineImage]]:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    inline_images: list[InlineImage] = []
    if msg.is_multipart():
        for part in msg.walk():
            content_type = (part.get_content_type() or "").lower()
            disposition = (part.get("Content-Disposition") or "").lower()
            content_id = _normalize_content_id(part.get("Content-ID", ""))
            if content_type in ("text/plain", "text/html") and "attachment" not in disposition:
                text = _decode_part_text(part)
                if not text:
                    continue
                if content_type == "text/html":
                    html_parts.append(text)
                else:
                    plain_parts.append(text)
                continue
            if not content_type.startswith("image/"):
                continue
            if not content_id:
                continue
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            inline_images.append(
                InlineImage(
                    content_id=content_id,
                    mime_type=content_type,
                    data=payload,
                    filename=decode_mime_words(part.get_filename() or ""),
                )
            )
    else:
        content_type = (msg.get_content_type() or "").lower()
        if content_type in ("text/plain", "text/html"):
            text = _decode_part_text(msg)
            if content_type == "text/html":
                html_parts.append(text)
            else:
                plain_parts.append(text)
    preferred_parts = plain_parts or [re.sub(r"<[^>]+>", " ", item) for item in html_parts]
    body_text = "\n".join(part for part in preferred_parts if part).strip()
    body_html = "\n".join(part for part in html_parts if part).strip()
    return body_text, body_html, inline_images


def extract_mail_text(msg: email.message.Message) -> str:
    '''
    函数用于从邮件消息中提取纯文本内容。
    该函数能够处理多部分邮件（包含附件和不同类型内容的邮件），
    自动过滤掉附件，提取文本内容（包括纯文本和 HTML 文本），
    并将 HTML 文本转换为纯文本格式，最终返回一个干净的纯文本字符串。
    '''
    body_text, _, _ = extract_mail_content(msg)
    return body_text


def parse_raw_mail_attachment(raw: bytes, msg_uid: bytes | str = b"") -> MailAttachment:
    msg = email.message_from_bytes(raw)
    subject = decode_mime_words(msg.get("Subject", ""))
    sender = decode_mime_words(msg.get("From", ""))
    sender_email = email.utils.parseaddr(sender)[1]
    body_text, body_html, inline_images = extract_mail_content(msg)
    uid_text = msg_uid.decode(errors="ignore") if isinstance(msg_uid, bytes) else str(msg_uid or "")
    return MailAttachment(
        sender=sender,
        sender_email=sender_email,
        subject=subject,
        message_id=decode_mime_words(msg.get("Message-ID", "")),
        date=decode_mime_words(msg.get("Date", "")),
        msg_uid=uid_text,
        local_path=Path(""),
        body_text=body_text,
        body_html=body_html,
        inline_images=inline_images,
        in_reply_to=decode_mime_words(msg.get("In-Reply-To", "")),
        references=decode_mime_words(msg.get("References", "")),
    )


def fetch_unread_raw_messages(mail: imaplib.IMAP4_SSL) -> list[tuple[bytes, bytes]]:
    status, data = mail.search(None, "UNSEEN")
    if status != "OK":
        return []
    messages: list[tuple[bytes, bytes]] = []
    for msg_id in reversed(data[0].split()):
        fetch_status, msg_data = mail.fetch(msg_id, "(BODY.PEEK[])")
        if fetch_status != "OK":
            continue
        raw = None
        for item in msg_data:
            if isinstance(item, tuple) and len(item) >= 2:
                raw = item[1]
                break
        if raw:
            messages.append((msg_id, raw))
    return messages


def download_unread_excel_attachments(
    email_addr: str,
    email_password: str,
    imap_host: str,
    imap_port: int,
    folder: str,
    download_dir: Path,
    attachment_name_contains: Optional[str] = None,
    skip_message_ids: Optional[set[str]] = None,
    snapshot_writer: SnapshotWriter | None = None,
    logger: Logger | None = None,
) -> list[MailAttachment]:
    '''
    写入处理步骤的快照信息
    
    该函数用于记录下载过程中的各个步骤信息，便于追踪和调试。
    它会调用外部提供的 snapshot_writer 函数（如果存在）来写入快照。
    
    参数:
        step: str - 步骤标识符，用于标识当前处理的步骤
        lines: list[str] - 要记录的信息行列表
    
    返回值:
        None - 无返回值
    '''
    def write_snapshot(step: str, lines: list[str]) -> None:
        if snapshot_writer is not None:
            snapshot_writer(step, lines)

    download_dir.mkdir(parents=True, exist_ok=True)
    target_dir = download_dir / datetime.now().strftime("%Y%m%d")
    target_dir.mkdir(parents=True, exist_ok=True)
    attachments: list[MailAttachment] = []

    write_snapshot(
        "01_prepare",
        [
            f"IMAP Host: {imap_host}:{imap_port}",
            f"Folder: {folder}",
            f"DownloadDir: {target_dir}",
        ],
    )

    with imaplib.IMAP4_SSL(imap_host, imap_port) as mail:
        write_snapshot("02_connect_ok", [f"Connected: {imap_host}:{imap_port}"])
        mail.login(email_addr, email_password)
        write_snapshot("03_login_ok", [f"Login: {email_addr}"])
        status, _ = mail.select(encode_imap_mailbox(folder))
        if status != "OK":
            raise RuntimeError(f"无法打开邮箱文件夹: {folder}")
        write_snapshot("04_select_folder_ok", [f"Folder selected: {folder}"])

        status, data = mail.search(None, "UNSEEN")
        if status != "OK":
            raise RuntimeError("搜索未读邮件失败")

        ids = data[0].split()
        write_snapshot("05_search_unseen", [f"Unseen count: {len(ids)}"])
        if not ids:
            write_snapshot("06_no_unseen", ["No unread email found."])
            return attachments

        for msg_id in reversed(ids):
            fetch_status, msg_data = mail.fetch(msg_id, "(BODY.PEEK[])")
            if fetch_status != "OK":
                write_snapshot("07_fetch_failed", [f"MsgID: {msg_id.decode(errors='ignore')}", f"Fetch status: {fetch_status}"])
                continue

            raw = None
            for item in msg_data:
                if isinstance(item, tuple) and len(item) >= 2:
                    raw = item[1]
                    break
            if not raw:
                write_snapshot("08_empty_raw", [f"MsgID: {msg_id.decode(errors='ignore')}", "Raw body missing"])
                continue

            msg = email.message_from_bytes(raw)
            subject = decode_mime_words(msg.get("Subject", ""))
            sender = decode_mime_words(msg.get("From", ""))
            sender_email = email.utils.parseaddr(sender)[1]
            message_id = decode_mime_words(msg.get("Message-ID", ""))
            if skip_message_ids and message_id and message_id in skip_message_ids:
                mail.store(msg_id, "+FLAGS", "\\Seen")
                write_snapshot(
                    "09_skip_processed_mail",
                    [
                        f"MsgID: {msg_id.decode(errors='ignore')}",
                        f"Message-ID: {message_id}",
                        "Reason: already processed in runtime mail store",
                    ],
                )
                continue

            date = decode_mime_words(msg.get("Date", ""))
            in_reply_to = decode_mime_words(msg.get("In-Reply-To", ""))
            references = decode_mime_words(msg.get("References", ""))
            body_text, body_html, inline_images = extract_mail_content(msg)
            write_snapshot(
                "09_open_mail",
                [
                    f"MsgID: {msg_id.decode(errors='ignore')}",
                    f"Subject: {subject}",
                    f"Sender: {sender_email}",
                ],
            )

            picked = False
            for part in msg.walk():
                filename = part.get_filename()
                if not filename:
                    continue
                filename = decode_mime_words(filename)
                filename = unquote(filename)
                ext = Path(filename).suffix.lower()
                if ext not in (".xlsx", ".xls"):
                    continue
                if attachment_name_contains and attachment_name_contains not in filename:
                    continue

                write_snapshot(
                    "10_found_excel_attachment",
                    [
                        f"MsgID: {msg_id.decode(errors='ignore')}",
                        f"Attachment: {filename}",
                    ],
                )

                payload = part.get_payload(decode=True)
                if payload is None:
                    write_snapshot(
                        "11_attachment_decode_failed",
                        [
                            f"MsgID: {msg_id.decode(errors='ignore')}",
                            f"Attachment: {filename}",
                        ],
                    )
                    continue

                path = unique_path(target_dir / safe_filename(filename))
                path.write_bytes(payload)
                if logger is not None:
                    logger(f"已下载附件: {path}")
                write_snapshot(
                    "12_attachment_saved",
                    [
                        f"MsgID: {msg_id.decode(errors='ignore')}",
                        f"Saved: {path}",
                    ],
                )
                attachments.append(
                    MailAttachment(
                        sender=sender,
                        sender_email=sender_email,
                        subject=subject,
                        message_id=message_id,
                        date=date,
                        msg_uid=msg_id.decode(errors="ignore"),
                        local_path=path,
                        body_text=body_text,
                        body_html=body_html,
                        inline_images=inline_images,
                        in_reply_to=in_reply_to,
                        references=references,
                    )
                )
                picked = True
                break
            if not picked:
                write_snapshot(
                    "13_no_excel_in_mail",
                    [
                        f"MsgID: {msg_id.decode(errors='ignore')}",
                        f"Subject: {subject}",
                    ],
                )
    write_snapshot("14_done", [f"Downloaded excel count: {len(attachments)}"])
    return attachments


def download_unread_excel_attachment(
    email_addr: str,
    email_password: str,
    imap_host: str,
    imap_port: int,
    folder: str,
    download_dir: Path,
    attachment_name_contains: Optional[str] = None,
    skip_message_ids: Optional[set[str]] = None,
    snapshot_writer: SnapshotWriter | None = None,
    logger: Logger | None = None,
) -> MailAttachment:
    # 下载附件
    #### 下载所有附件以后，返回第一个符合条件的附件
    # 这样效率很低啊，
    # 应该在下载过程中一旦找到符合条件的附件就返回，
    # 不需要继续下载后续邮件了
    rows = download_unread_excel_attachments(
        email_addr=email_addr,
        email_password=email_password,
        imap_host=imap_host,
        imap_port=imap_port,
        folder=folder,
        download_dir=download_dir,
        attachment_name_contains=attachment_name_contains,
        skip_message_ids=skip_message_ids,
        snapshot_writer=snapshot_writer,
        logger=logger,
    )
    if not rows:
        raise RuntimeError("未在未读邮件中找到符合条件的 Excel 附件")
    return rows[0]


def mark_mail_as_seen(
    email_addr: str,
    email_password: str,
    imap_host: str,
    imap_port: int,
    folder: str,
    msg_uid: str,
    message_id: str = "",
) -> None:
    if not msg_uid and not message_id:
        return
    with imaplib.IMAP4_SSL(imap_host, imap_port) as mail:
        mail.login(email_addr, email_password)
        status, _ = mail.select(encode_imap_mailbox(folder))
        if status != "OK":
            return
        if message_id:
            search_status, msg_ids = mail.search(None, "HEADER", "Message-ID", f'"{message_id}"')
            if search_status == "OK" and msg_ids and msg_ids[0]:
                for target_id in msg_ids[0].split():
                    mail.store(target_id, "+FLAGS", "\\Seen")
                return
        if msg_uid:
            mail.store(msg_uid.encode(), "+FLAGS", "\\Seen")


def _ensure_mailbox_exists(mail: imaplib.IMAP4_SSL, encoded_mailbox: str) -> bool:
    status, _ = mail.select(encoded_mailbox)
    if status == "OK":
        return True
    create_status, _ = mail.create(encoded_mailbox)
    if create_status != "OK":
        return False
    status, _ = mail.select(encoded_mailbox)
    return status == "OK"


def move_mail_to_folder(
    email_addr: str,
    email_password: str,
    imap_host: str,
    imap_port: int,
    folder: str,
    msg_uid: str,
    target_folder: str,
    message_id: str = "",
) -> None:
    """
    将指定邮件从原始文件夹移动到目标文件夹，不保留已读标记。
    """
    with imaplib.IMAP4_SSL(imap_host, imap_port) as mail:
        mail.login(email_addr, email_password)
        encoded_folder = encode_imap_mailbox(folder)
        status, _ = mail.select(encoded_folder)
        if status != "OK":
            return
        mail_id = msg_uid.encode()
        mail.store(mail_id, "-FLAGS", "\\Seen")
        if not target_folder:
            return
        encoded_target = encode_imap_mailbox(target_folder)
        if not _ensure_mailbox_exists(mail, encoded_target):
            return
        mail.select(encoded_folder)
        copy_status, _ = mail.copy(mail_id, encoded_target)
        if copy_status != "OK":
            return
        try:
            target_status, _ = mail.select(encoded_target)
            if target_status == "OK" and message_id:
                search_status, msg_ids = mail.search(None, "HEADER", "Message-ID", f'"{message_id}"')
                if search_status == "OK" and msg_ids and msg_ids[0]:
                    for target_mid in msg_ids[0].split():
                        mail.store(target_mid, "-FLAGS", "\\Seen")
        except Exception:
            pass
        mail.select(encoded_folder)
        mail.store(mail_id, "+FLAGS", "\\Deleted")
        mail.expunge()


def move_mail_to_todo(
    email_addr: str,
    email_password: str,
    imap_host: str,
    imap_port: int,
    folder: str,
    msg_uid: str,
    todo_folder: str,
    message_id: str = "",
) -> None:
    """
    将指定邮件从原始文件夹移动到待办文件夹。
    """
    move_mail_to_folder(
        email_addr=email_addr,
        email_password=email_password,
        imap_host=imap_host,
        imap_port=imap_port,
        folder=folder,
        msg_uid=msg_uid,
        target_folder=todo_folder,
        message_id=message_id,
    )
