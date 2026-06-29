from __future__ import annotations

from pydantic import BaseModel, Field


class MesImportRequest(BaseModel):
    excel_path: str = Field(..., description="待导入 Excel 绝对路径")
    show_browser: bool = False
    generate_quote_sheet: bool = False
    export_quote_xlsx: bool = False
    export_dir: str | None = None
    retry_with_autofix: bool = False
