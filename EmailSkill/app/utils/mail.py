from __future__ import annotations

from email.header import decode_header


def decode_mime_words(value: str | None) -> str:
    if not value:
        return ""
    out: list[str] = []
    for text, charset in decode_header(value):
        if isinstance(text, bytes):
            try:
                out.append(text.decode(charset or "utf-8", errors="replace"))
            except LookupError:
                out.append(text.decode("utf-8", errors="replace"))
        else:
            out.append(text)
    return "".join(out)
