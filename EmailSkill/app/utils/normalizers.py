from __future__ import annotations

import re


def norm_email(value: str) -> str:
    return (value or "").strip().lower()


def norm_customer_name(value: str) -> str:
    text = (value or "").strip()
    text = text.replace("（", "(").replace("）", ")")
    return re.sub(r"\s+", "", text)
