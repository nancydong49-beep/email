from __future__ import annotations

from email.message import EmailMessage

from app.adapters.mail.imap_download import (
    encode_imap_mailbox,
    extract_mail_content,
    extract_mail_text,
    fetch_unread_raw_messages,
    mark_mail_as_seen,
    move_mail_to_folder,
    parse_raw_mail_attachment,
)


def test_extract_mail_text_prefers_visible_text_parts() -> None:
    msg = EmailMessage()
    msg["Subject"] = "test"
    msg.set_content("plain text body")
    msg.add_alternative("<html><body><p>html body</p></body></html>", subtype="html")
    msg.add_attachment(b"xlsx-bytes", maintype="application", subtype="vnd.ms-excel", filename="test.xlsx")

    text = extract_mail_text(msg)

    assert text == "plain text body"
    assert "xlsx-bytes" not in text


def test_extract_mail_text_avoids_duplicate_html_fallback() -> None:
    msg = EmailMessage()
    msg["Subject"] = "test"
    msg.set_content("我想问一下价格\n\n董莎莎ゝ\n1264465302@qq.com")
    msg.add_alternative(
        "<html><body><p>我想问一下价格</p><p>董莎莎ゝ</p><p>1264465302@qq.com</p></body></html>",
        subtype="html",
    )

    text = extract_mail_text(msg)

    assert text == "我想问一下价格\n\n董莎莎ゝ\n1264465302@qq.com"


def test_extract_mail_content_keeps_html_and_inline_images() -> None:
    msg = EmailMessage()
    msg["Subject"] = "test"
    msg.set_content("plain text body")
    msg.add_alternative(
        '<html><body><p>html body</p><img src="cid:image001"></body></html>',
        subtype="html",
    )
    html_part = msg.get_body(preferencelist=("html",))
    assert html_part is not None
    html_part.add_related(
        b"png-bytes",
        maintype="image",
        subtype="png",
        cid="<image001>",
        disposition="inline",
    )

    body_text, body_html, inline_images = extract_mail_content(msg)

    assert body_text == "plain text body"
    assert 'src="cid:image001"' in body_html
    assert len(inline_images) == 1
    assert inline_images[0].content_id == "image001"
    assert inline_images[0].mime_type == "image/png"
    assert inline_images[0].data == b"png-bytes"


def test_parse_raw_mail_attachment_builds_domain_model() -> None:
    msg = EmailMessage()
    msg["Subject"] = "Re: Q1"
    msg["From"] = "客户 <customer@example.com>"
    msg["Message-ID"] = "<m1>"
    msg["Date"] = "Fri, 24 Apr 2026 10:00:00 +0800"
    msg["In-Reply-To"] = "<source>"
    msg["References"] = "<source>"
    msg.set_content("确认下单")

    parsed = parse_raw_mail_attachment(msg.as_bytes(), b"42")

    assert parsed.sender_email == "customer@example.com"
    assert parsed.subject == "Re: Q1"
    assert parsed.message_id == "<m1>"
    assert parsed.msg_uid == "42"
    assert parsed.body_text == "确认下单"
    assert parsed.in_reply_to == "<source>"


def test_fetch_unread_raw_messages_returns_latest_first() -> None:
    class FakeMail:
        def search(self, charset, criteria):
            assert charset is None
            assert criteria == "UNSEEN"
            return "OK", [b"1 2"]

        def fetch(self, msg_id, query):
            assert query == "(BODY.PEEK[])"
            return "OK", [(b"ignored", b"raw-" + msg_id)]

    assert fetch_unread_raw_messages(FakeMail()) == [(b"2", b"raw-2"), (b"1", b"raw-1")]


def test_mark_mail_as_seen_updates_seen_flag(monkeypatch) -> None:
    commands: list[tuple] = []

    class FakeMail:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return None

        def login(self, email_addr, email_password):
            commands.append(("login", email_addr, email_password))

        def select(self, folder):
            commands.append(("select", folder))
            return "OK", []

        def search(self, charset, *criteria):
            commands.append(("search", charset, *criteria))
            return "OK", [b"77"]

        def store(self, msg_id, action, flag):
            commands.append(("store", msg_id, action, flag))
            return "OK", []

    monkeypatch.setattr("app.adapters.mail.imap_download.imaplib.IMAP4_SSL", lambda host, port: FakeMail())

    mark_mail_as_seen(
        email_addr="user@example.com",
        email_password="secret",
        imap_host="imap.example.com",
        imap_port=993,
        folder="INBOX",
        msg_uid="123",
        message_id="<m1>",
    )

    assert commands == [
        ("login", "user@example.com", "secret"),
        ("select", "INBOX"),
        ("search", None, "HEADER", "Message-ID", '"<m1>"'),
        ("store", b"77", "+FLAGS", "\\Seen"),
    ]


def test_mark_mail_as_seen_falls_back_to_msg_uid_when_search_misses(monkeypatch) -> None:
    commands: list[tuple] = []

    class FakeMail:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return None

        def login(self, email_addr, email_password):
            commands.append(("login", email_addr, email_password))

        def select(self, folder):
            commands.append(("select", folder))
            return "OK", []

        def search(self, charset, *criteria):
            commands.append(("search", charset, *criteria))
            return "OK", [b""]

        def store(self, msg_id, action, flag):
            commands.append(("store", msg_id, action, flag))
            return "OK", []

    monkeypatch.setattr("app.adapters.mail.imap_download.imaplib.IMAP4_SSL", lambda host, port: FakeMail())

    mark_mail_as_seen(
        email_addr="user@example.com",
        email_password="secret",
        imap_host="imap.example.com",
        imap_port=993,
        folder="INBOX",
        msg_uid="123",
        message_id="<m1>",
    )

    assert commands == [
        ("login", "user@example.com", "secret"),
        ("select", "INBOX"),
        ("search", None, "HEADER", "Message-ID", '"<m1>"'),
        ("store", b"123", "+FLAGS", "\\Seen"),
    ]


def test_encode_imap_mailbox_supports_chinese_folder_name() -> None:
    assert encode_imap_mailbox("待办邮件") == "&X4VSnpCuTvY-"


def test_mark_mail_as_seen_encodes_non_ascii_folder(monkeypatch) -> None:
    commands: list[tuple] = []

    class FakeMail:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return None

        def login(self, email_addr, email_password):
            commands.append(("login", email_addr, email_password))

        def select(self, folder):
            commands.append(("select", folder))
            return "OK", []

        def search(self, charset, *criteria):
            commands.append(("search", charset, *criteria))
            return "OK", [b"77"]

        def store(self, msg_id, action, flag):
            commands.append(("store", msg_id, action, flag))
            return "OK", []

    monkeypatch.setattr("app.adapters.mail.imap_download.imaplib.IMAP4_SSL", lambda host, port: FakeMail())

    mark_mail_as_seen(
        email_addr="user@example.com",
        email_password="secret",
        imap_host="imap.example.com",
        imap_port=993,
        folder="待办邮件",
        msg_uid="123",
        message_id="<m1>",
    )

    assert commands[1] == ("select", "&X4VSnpCuTvY-")


def test_move_mail_to_folder_creates_missing_mailbox_and_keeps_message_unread(monkeypatch) -> None:
    commands: list[tuple] = []
    selected_target = {"value": False}
    encoded_target = encode_imap_mailbox("非引物邮件")

    class FakeMail:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return None

        def login(self, email_addr, email_password):
            commands.append(("login", email_addr, email_password))

        def select(self, folder):
            commands.append(("select", folder))
            if folder == encoded_target and not selected_target["value"]:
                selected_target["value"] = True
                return "NO", []
            return "OK", []

        def create(self, folder):
            commands.append(("create", folder))
            return "OK", []

        def copy(self, msg_id, folder):
            commands.append(("copy", msg_id, folder))
            return "OK", []

        def search(self, charset, *criteria):
            commands.append(("search", charset, *criteria))
            return "OK", [b"501"]

        def store(self, msg_id, action, flag):
            commands.append(("store", msg_id, action, flag))
            return "OK", []

        def expunge(self):
            commands.append(("expunge",))
            return "OK", []

    monkeypatch.setattr("app.adapters.mail.imap_download.imaplib.IMAP4_SSL", lambda host, port: FakeMail())

    move_mail_to_folder(
        email_addr="user@example.com",
        email_password="secret",
        imap_host="imap.example.com",
        imap_port=993,
        folder="INBOX",
        msg_uid="123",
        target_folder="非引物邮件",
        message_id="<m1>",
    )

    assert ("create", encoded_target) in commands
    assert ("copy", b"123", encoded_target) in commands
    assert ("store", b"123", "-FLAGS", "\\Seen") in commands
    assert ("store", b"501", "-FLAGS", "\\Seen") in commands
    assert ("store", b"123", "+FLAGS", "\\Deleted") in commands
