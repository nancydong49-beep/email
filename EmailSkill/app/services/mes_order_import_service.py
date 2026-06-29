from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
import re

from openpyxl.utils.cell import column_index_from_string

from app.core.paths import DEFAULT_OUTPUT_ROOT
from app.adapters.excel.quote_export import cleanup_quote_excel, extract_quote_total_amount
from app.adapters.excel.workbook import fill_default_od_when_quantity_missing, read_excel_context
from app.adapters.mes.api_client import MesApiClient, MesApiError, MesApiValidationError
from app.adapters.mes.page_actions import run_mes_excel_autofix
from app.domain.models.autofix import StructuredError
from app.services.customer_review_artifacts import build_customer_review_summary_lines


@dataclass
class MesImportOptions:
    excel_path: Path
    web_url: str
    web_user: str
    web_password: str
    show_browser: bool = False
    generate_quote_sheet: bool = False
    export_quote_xlsx: bool = False
    export_dir: Path | None = None
    retry_with_autofix: bool = False
    production_type: str = "SINGLE"
    quote_discount: float = 1.0
    quote_freight: float = 0.0


class MesOrderImportService:
    def run(self, options: MesImportOptions) -> dict:
        export_dir = options.export_dir or DEFAULT_OUTPUT_ROOT
        export_dir.mkdir(parents=True, exist_ok=True)
        if options.retry_with_autofix:
            return self._run_with_llm_rag_fix(options=options, export_dir=export_dir)
        try:
            return self._run_once(options=options, excel_path=options.excel_path, export_dir=export_dir, used_autofix=False)
        except Exception as first_error:
            return {
                "ok": False,
                "excel": str(options.excel_path),
                "error": str(first_error),
                "used_autofix": False,
            }

    def _run_with_llm_rag_fix(self, *, options: MesImportOptions, export_dir: Path) -> dict:
        try:
            result = self._run_once(options=options, excel_path=options.excel_path, export_dir=export_dir, used_autofix=False)
            result["excel"] = str(options.excel_path)
            return result
        except MesApiValidationError as first_error:
            structured_errors = self._mes_validation_error_to_structured_errors(first_error, excel_path=options.excel_path)
        except Exception as first_error:
            return {
                "ok": False,
                "excel": str(options.excel_path),
                "error": str(first_error),
                "used_autofix": False,
            }

        try:
            fixed_excel = run_mes_excel_autofix(
                excel_path=options.excel_path,
                structured_errors=structured_errors,
            )
            return self._customer_review_required_result(
                original_excel=options.excel_path,
                fixed_excel=fixed_excel,
                used_autofix=True,
            )
        except Exception as retry_error:
            return {
                "ok": False,
                "excel": str(options.excel_path),
                "error": str(retry_error),
                "used_autofix": True,
            }

    @staticmethod
    def _customer_review_required_result(
        *,
        original_excel: Path,
        fixed_excel: Path,
        used_autofix: bool,
    ) -> dict:
        return {
            "ok": False,
            "status": "customer_review_required",
            "excel": str(original_excel),
            "retry_excel": str(fixed_excel),
            "customer_review_required": True,
            "reviewed_attachment_path": str(fixed_excel),
            "review_summary_lines": build_customer_review_summary_lines(fixed_excel=fixed_excel),
            "used_autofix": used_autofix,
        }

    def _run_once(self, *, options: MesImportOptions, excel_path: Path, export_dir: Path, used_autofix: bool) -> dict:
        client = MesApiClient(
            base_url=options.web_url,
            username=options.web_user,
            password=options.web_password,
        )
        try:
            od_changes = fill_default_od_when_quantity_missing(excel_path)
            import_data = client.import_production_order_data(
                production_type=options.production_type,
                creator=options.web_user,
                file_path=excel_path,
            )
            production_order_number = str(import_data.get("productionOrderNumber") or "").strip() or None
            production_order_id = self._require_int(import_data.get("id"), "生产订单 ID")

            result = {
                "ok": True,
                "excel": str(excel_path),
                "production_order_number": production_order_number,
                "production_order_id": production_order_id,
                "quote_sheet_generated": False,
                "quote_exported": False,
                "quote_export_path": None,
                "quote_cleaned": False,
                "quote_cleaned_path": None,
                "quote_original_copy_path": None,
                "quote_total_amount": None,
                "quote_order_number": None,
                "used_autofix": used_autofix,
                "default_od_filled_count": len(od_changes),
            }

            if not (options.generate_quote_sheet or options.export_quote_xlsx):
                return result

            quote_created = client.create_quote_order(production_order_id=production_order_id)
            quote_data = client._extract_data(quote_created)
            quote_order_number = str(quote_data.get("quoteOrderNumber") or "").strip() or None
            result["quote_sheet_generated"] = bool(quote_order_number)
            result["quote_order_number"] = quote_order_number

            if not options.export_quote_xlsx:
                return result
            if not quote_order_number:
                raise MesApiError("创建报价单成功但未返回报价单号，无法继续导出")

            client.calc_quote_price_and_persist(
                quote_order_number=quote_order_number,
                discount=options.quote_discount,
            )
            if options.quote_freight:
                client.calc_quote_freight(
                    quote_order_number=quote_order_number,
                    freight=options.quote_freight,
                )

            quote_export_path = client.export_quote_excel(
                quote_order_number=quote_order_number,
                output_dir=export_dir,
                english=False,
            )
            cleanup_result = cleanup_quote_excel(quote_export_path)
            quote_total_amount = extract_quote_total_amount(cleanup_result.cleaned_path)

            result.update(
                {
                    "quote_exported": True,
                    "quote_export_path": str(quote_export_path),
                    "quote_cleaned": True,
                    "quote_cleaned_path": str(cleanup_result.cleaned_path),
                    "quote_original_copy_path": str(cleanup_result.original_copy_path),
                    "quote_total_amount": quote_total_amount,
                }
            )
            return result
        finally:
            client.close()

    def describe_scope(self, excel_path: Path) -> dict[str, str]:
        return {
            "excel": str(excel_path),
            "status": "planned",
            "message": "MES 导入服务已切换为 HTTP API 调用，不再依赖浏览器标签定位。",
        }

    @staticmethod
    def _require_int(value: object, label: str) -> int:
        try:
            return int(str(value))
        except Exception as exc:
            raise MesApiError(f"{label}缺失或格式非法: {value!r}") from exc

    @staticmethod
    def _mes_validation_error_to_structured_errors(
        exc: MesApiValidationError,
        *,
        excel_path: Path,
    ) -> list[StructuredError]:
        try:
            _, headers, _, _, _ = read_excel_context(excel_path)
        except Exception:
            headers = {}
        column_by_index = {column_index: column_name for column_name, column_index in headers.items()}
        structured_errors: list[StructuredError] = []
        for item in exc.details:
            if not isinstance(item, dict):
                continue
            full_cell_ref = str(item.get("fullCellRef") or item.get("cellAddress") or "").strip()
            row_number = None
            column_name = None
            match = re.search(r"!([A-Z]+)(\d+)$", full_cell_ref)
            if match:
                try:
                    row_number = int(match.group(2))
                except Exception:
                    row_number = None
                try:
                    column_name = column_by_index.get(column_index_from_string(match.group(1)))
                except Exception:
                    column_name = None
            structured_errors.append(
                StructuredError(
                    row_number=row_number,
                    column_name=column_name,
                    error_type="mes_validation",
                    raw_message=str(item.get("message") or exc).strip(),
                )
            )
        return structured_errors


def build_default_mes_import_options(excel_path: Path) -> MesImportOptions:
    return MesImportOptions(
        excel_path=excel_path,
        web_url=os.getenv("DY_WEB_URL", "").strip(),
        web_user=os.getenv("DY_WEB_USER", ""),
        web_password=os.getenv("DY_WEB_PASSWORD", ""),
        export_dir=DEFAULT_OUTPUT_ROOT,
    )
