from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class InlineImage:
    content_id: str
    mime_type: str
    data: bytes
    filename: str = ""


@dataclass
class MailAttachment:
    sender: str
    sender_email: str
    subject: str
    message_id: str
    date: str
    msg_uid: str
    local_path: Path
    body_text: str
    body_html: str = ""
    inline_images: list[InlineImage] = field(default_factory=list)
    in_reply_to: str = ""
    references: str = ""


@dataclass
class ImportResult:
    production_order_number: str | None
    production_order_id: int | None = None
    customer_review_required: bool = False
    reviewed_attachment_path: Path | None = None
    review_summary_lines: list[str] = field(default_factory=list)
