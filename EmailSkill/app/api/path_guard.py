from __future__ import annotations

from pathlib import Path
from typing import Sequence

from fastapi import HTTPException

from app.core.paths import DATA_DIR


def allowed_api_roots() -> tuple[Path, ...]:
    return (DATA_DIR.expanduser().resolve(),)


def _is_within_base(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def resolve_allowed_api_path(
    value: str | Path | None,
    *,
    field_name: str,
    default: Path | None = None,
    allowed_roots: Sequence[Path] | None = None,
) -> Path:
    target = value if value is not None else default
    if target is None:
        raise HTTPException(status_code=400, detail=f"{field_name} 缺少有效路径")

    resolved = Path(target).expanduser().resolve()
    roots = tuple(Path(root).expanduser().resolve() for root in (allowed_roots or allowed_api_roots()))
    if not any(_is_within_base(resolved, root) for root in roots):
        raise HTTPException(status_code=400, detail=f"{field_name} 超出允许目录，必须位于 data/ 目录内")
    return resolved
