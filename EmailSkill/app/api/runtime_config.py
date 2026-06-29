from __future__ import annotations

import os

from fastapi import HTTPException


def required_env(name: str, *, label: str) -> str:
    value = os.getenv(name, "").strip()
    if value:
        return value
    raise HTTPException(status_code=500, detail=f"{label} 未配置环境变量 {name}")


def optional_env(name: str, default: str) -> str:
    return os.getenv(name, default).strip()


def optional_int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=f"环境变量 {name} 不是合法整数") from exc
