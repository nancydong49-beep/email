from __future__ import annotations

import re
from pathlib import Path

from openpyxl import load_workbook


def _extract_order_contact_fields(path: Path) -> tuple[str, str, str]:
    workbook = load_workbook(path, data_only=True)
    worksheet = workbook[workbook.sheetnames[0]]

    def norm(value: str) -> str:
        return re.sub(r"[\s:*：]+", "", value)

    customer_unit = ""
    customer_name = ""
    sales_name = ""
    unit_keys = {"客户单位"}
    # , "客户名称", "订购老师"
    name_keys = {"客户姓名"}
    sales_keys = {"销售姓名"}

    max_row = min(worksheet.max_row, 40)
    max_column = min(worksheet.max_column, 20)    

    for row_index in range(1, max_row + 1):
        for column_index in range(1, max_column + 1):
            value = worksheet.cell(row_index, column_index).value
            if not isinstance(value, str):
                continue
            text = value.strip()
            if not text:
                continue
            normalized = norm(text)

            def pick_value() -> str:
                right = worksheet.cell(row_index, column_index + 1).value
                if right not in (None, ""):
                    return str(right).strip()
                match = re.search(r"[：:]\s*(.+)$", text)
                if match:
                    return match.group(1).strip()
                return ""

            if not customer_unit and any(key in normalized for key in unit_keys):
                customer_unit = pick_value() or customer_unit
            if not customer_name and any(key in normalized for key in name_keys):
                customer_name = pick_value() or customer_name
            if not sales_name and any(key in normalized for key in sales_keys):
                sales_name = pick_value() or sales_name
            if customer_unit and customer_name and sales_name:
                return customer_unit, customer_name, sales_name
    return customer_unit or "客户单位未知", customer_name or "客户名称未知", sales_name


def extract_customer_unit_and_name(path: Path) -> tuple[str, str]:
    """
    提取客户的单位和姓名。
    """
    customer_unit, customer_name, _ = _extract_order_contact_fields(path)
    return customer_unit, customer_name


def extract_sales_name(path: Path) -> str:
    """
    提取订购表中的销售姓名。
    """
    _, _, sales_name = _extract_order_contact_fields(path)
    return sales_name
