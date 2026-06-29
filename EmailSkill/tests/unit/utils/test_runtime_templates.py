from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

from app.utils.runtime_templates import ensure_runtime_reference_templates


def test_ensure_runtime_reference_templates_creates_expected_workbooks(tmp_path: Path) -> None:
    guest_path = tmp_path / "guest_message.xlsx"
    sales_path = tmp_path / "SalesList.xlsx"

    result = ensure_runtime_reference_templates(
        guest_message_path=guest_path,
        sales_list_path=sales_path,
    )

    assert result == {
        "guest_message_created": True,
        "sales_list_created": True,
    }

    guest_workbook = load_workbook(guest_path, data_only=True)
    guest_sheet = guest_workbook[guest_workbook.sheetnames[0]]
    assert guest_sheet.title == "guest_message"
    assert guest_sheet["A2"].value == "客户名称"
    assert guest_sheet["B2"].value == "默认业务员"

    sales_workbook = load_workbook(sales_path, data_only=True)
    sales_sheet = sales_workbook[sales_workbook.sheetnames[0]]
    assert sales_sheet.title == "sales_list"
    assert sales_sheet["A1"].value == "客户单位"
    assert sales_sheet["B1"].value == "引物/是否直接合成，不需客户邮件确认"


def test_ensure_runtime_reference_templates_skips_existing_without_overwrite(tmp_path: Path) -> None:
    guest_path = tmp_path / "guest_message.xlsx"
    sales_path = tmp_path / "SalesList.xlsx"
    ensure_runtime_reference_templates(
        guest_message_path=guest_path,
        sales_list_path=sales_path,
    )

    result = ensure_runtime_reference_templates(
        guest_message_path=guest_path,
        sales_list_path=sales_path,
        overwrite=False,
    )

    assert result == {
        "guest_message_created": False,
        "sales_list_created": False,
    }
