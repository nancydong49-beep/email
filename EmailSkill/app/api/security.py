from __future__ import annotations

import os

from fastapi import Header, HTTPException


def configured_api_key() -> str:
    return os.getenv("EMAILSKILL_API_KEY", "").strip()


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    expected = configured_api_key()
    if not expected:
        return
    if x_api_key != expected:
        raise HTTPException(status_code=401, detail="Missing or invalid API key")
