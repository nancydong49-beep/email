from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.path_guard import resolve_allowed_api_path
from app.api.runtime_config import required_env
from app.api.security import require_api_key
from app.schemas.mes_import import MesImportRequest
from app.services.mes_order_import_service import MesImportOptions, MesOrderImportService


router = APIRouter(prefix="/mes", tags=["mes"], dependencies=[Depends(require_api_key)])
service = MesOrderImportService()


@router.post("/import")
def import_order(request: MesImportRequest) -> dict:
    options = MesImportOptions(
        excel_path=resolve_allowed_api_path(request.excel_path, field_name="excel_path"),
        web_url=required_env("DY_WEB_URL", label="MES 地址"),
        web_user=required_env("DY_WEB_USER", label="MES 账号"),
        web_password=required_env("DY_WEB_PASSWORD", label="MES 密码"),
        show_browser=request.show_browser,
        generate_quote_sheet=request.generate_quote_sheet,
        export_quote_xlsx=request.export_quote_xlsx,
        export_dir=resolve_allowed_api_path(request.export_dir, field_name="export_dir") if request.export_dir else None,
        retry_with_autofix=request.retry_with_autofix,
    )
    return service.run(options)
