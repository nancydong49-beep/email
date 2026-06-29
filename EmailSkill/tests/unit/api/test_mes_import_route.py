from __future__ import annotations

from pathlib import Path

import pytest


pytest.importorskip("fastapi")
from fastapi import HTTPException

from app.api.routes.mes_import import import_order
from app.schemas.mes_import import MesImportRequest


def _allow_tmp_api_paths(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("app.api.path_guard.allowed_api_roots", lambda: (tmp_path.resolve(),))


def _set_mes_env(monkeypatch) -> None:
    monkeypatch.setenv("DY_WEB_URL", "http://example.com")
    monkeypatch.setenv("DY_WEB_USER", "u")
    monkeypatch.setenv("DY_WEB_PASSWORD", "p")


def test_mes_import_route_invokes_service(monkeypatch, tmp_path: Path) -> None:
    def fake_run(self, options):
        return {
            "status": "ok",
            "excel_path": str(options.excel_path),
            "export_dir": str(options.export_dir) if options.export_dir else None,
        }

    monkeypatch.setattr("app.api.routes.mes_import.MesOrderImportService.run", fake_run)
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    _set_mes_env(monkeypatch)

    result = import_order(
        MesImportRequest(
            excel_path=str(tmp_path / "input.xlsx"),
            export_dir=str(tmp_path / "export"),
            retry_with_autofix=True,
        )
    )

    assert result["status"] == "ok"
    assert result["excel_path"] == str(tmp_path / "input.xlsx")


def test_mes_import_route_rejects_outside_allowed_root(monkeypatch, tmp_path: Path) -> None:
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    _set_mes_env(monkeypatch)

    with pytest.raises(HTTPException) as exc_info:
        import_order(
            MesImportRequest(
                excel_path=str(tmp_path.parent / "outside.xlsx"),
            )
        )

    assert exc_info.value.status_code == 400
    assert "必须位于 data/ 目录内" in exc_info.value.detail


def test_mes_import_route_requires_server_side_mes_credentials(monkeypatch, tmp_path: Path) -> None:
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    monkeypatch.delenv("DY_WEB_URL", raising=False)
    monkeypatch.setenv("DY_WEB_USER", "u")
    monkeypatch.setenv("DY_WEB_PASSWORD", "p")

    with pytest.raises(HTTPException) as exc_info:
        import_order(MesImportRequest(excel_path=str(tmp_path / "input.xlsx")))

    assert exc_info.value.status_code == 500
    assert "DY_WEB_URL" in exc_info.value.detail
