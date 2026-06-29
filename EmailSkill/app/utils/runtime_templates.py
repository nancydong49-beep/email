from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook


def build_guest_message_template_workbook() -> Workbook:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "guest_message"
    worksheet["A1"] = "客户主数据模板"
    worksheet["A2"] = "客户名称"
    worksheet["B2"] = "默认业务员"
    return workbook


def build_sales_list_template_workbook() -> Workbook:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "sales_list"
    worksheet["A1"] = "客户单位"
    worksheet["B1"] = "引物/是否直接合成，不需客户邮件确认"
    return workbook


def write_workbook_template(path: Path, workbook: Workbook, *, overwrite: bool = False) -> bool:
    target = path.expanduser().resolve()
    if target.exists() and not overwrite:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(target)
    return True


def ensure_runtime_reference_templates(
    *,
    guest_message_path: Path,
    sales_list_path: Path,
    overwrite: bool = False,
) -> dict[str, bool]:
    guest_created = write_workbook_template(
        guest_message_path,
        build_guest_message_template_workbook(),
        overwrite=overwrite,
    )
    sales_created = write_workbook_template(
        sales_list_path,
        build_sales_list_template_workbook(),
        overwrite=overwrite,
    )
    return {
        "guest_message_created": guest_created,
        "sales_list_created": sales_created,
    }
