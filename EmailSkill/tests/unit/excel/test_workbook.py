from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from app.adapters.excel.workbook import (
    apply_patches,
    canonical_column,
    fill_default_od_when_quantity_missing,
    is_primer_order_excel,
    is_valid_excel_file,
    read_excel_context,
)
from app.domain.models.autofix import FieldPatch


def test_canonical_column_normalizes_variants() -> None:
    assert canonical_column("3'修饰▼") == "3'修饰"
    assert canonical_column("5’修饰") == "5'修饰"
    assert canonical_column("OD值") == "每管OD值"


def test_read_excel_context_detects_header_row(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    worksheet["A2"] = "*客户姓名:"
    worksheet["B2"] = "TEST"
    worksheet["A5"] = "*客户单位:"
    worksheet["B5"] = "华大大学"
    worksheet["A12"] = "引物ID"
    worksheet["B12"] = "引物名称*"
    worksheet["C12"] = "引物序列(5'to3')*"
    worksheet["A13"] = "P001"
    worksheet["B13"] = "HBV"
    worksheet["C13"] = "ATGC"
    excel_path = tmp_path / "sample.xlsx"
    workbook.save(excel_path)

    header_row, headers, row_context, document_context, sheet_name = read_excel_context(excel_path)

    assert header_row == 12
    assert headers["引物ID"] == 1
    assert 13 in row_context
    assert document_context["客户姓名"] == "TEST"
    assert document_context["客户单位"] == "华大大学"
    assert sheet_name == "订单表格"


def test_apply_patches_updates_first_sheet(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    worksheet["A12"] = "引物ID"
    worksheet["B12"] = "引物名称*"
    worksheet["C12"] = "引物序列(5'to3')*"
    worksheet["D12"] = "3'修饰"
    worksheet["A13"] = "P001"
    worksheet["B13"] = "HBV"
    worksheet["C13"] = "ATGC"
    worksheet["D13"] = "3'bhq1"

    excel_in = tmp_path / "single_sheet_patch.xlsx"
    excel_out = tmp_path / "single_sheet_patch_out.xlsx"
    workbook.save(excel_in)

    applied, rejected = apply_patches(
        excel_in,
        excel_out,
        [FieldPatch(row_number=13, column_name="3'修饰", new_value="3'BHQ1", reason="转大写", confidence=1.0)],
        {"3'修饰"},
    )

    assert not rejected
    assert applied[0]["sheet_name"] == "订单表格"
    assert is_valid_excel_file(excel_out) is True


def test_read_excel_context_and_apply_patches_prefer_order_sheet(tmp_path: Path) -> None:
    workbook = Workbook()
    wrong_sheet = workbook.active
    wrong_sheet.title = "Sheet1"
    wrong_sheet["A1"] = "这不是主表"

    worksheet = workbook.create_sheet("订单表格")
    worksheet["A2"] = "*客户姓名:"
    worksheet["B2"] = "TEST"
    worksheet["A12"] = "引物ID"
    worksheet["B12"] = "引物名称*"
    worksheet["C12"] = "引物序列(5'to3')*"
    worksheet["D12"] = "3'修饰"
    worksheet["A13"] = "P001"
    worksheet["B13"] = "HBV"
    worksheet["C13"] = "ATGC"
    worksheet["D13"] = "3'bhq1"

    excel_in = tmp_path / "multi_sheet.xlsx"
    excel_out = tmp_path / "multi_sheet_out.xlsx"
    workbook.save(excel_in)

    header_row, headers, row_context, document_context, sheet_name = read_excel_context(excel_in)

    assert header_row == 12
    assert headers["引物ID"] == 1
    assert 13 in row_context
    assert document_context["客户姓名"] == "TEST"
    assert sheet_name == "订单表格"

    applied, rejected = apply_patches(
        excel_in,
        excel_out,
        [FieldPatch(row_number=13, column_name="3'修饰", new_value="3'BHQ1", reason="转大写", confidence=1.0)],
        {"3'修饰"},
    )

    assert not rejected
    assert applied[0]["sheet_name"] == "订单表格"


def test_read_excel_context_requires_order_sheet(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Sheet1"
    worksheet["A12"] = "引物ID"
    worksheet["B12"] = "引物名称*"
    worksheet["C12"] = "引物序列(5'to3')*"
    worksheet["A13"] = "P001"
    worksheet["B13"] = "HBV"
    worksheet["C13"] = "ATGC"

    excel_path = tmp_path / "missing_order_sheet.xlsx"
    workbook.save(excel_path)

    with pytest.raises(RuntimeError, match="Excel 缺少目标工作表: 订单表格"):
        read_excel_context(excel_path)


def test_fill_default_od_when_od_and_nmole_are_both_blank(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    worksheet["A12"] = "引物ID"
    worksheet["B12"] = "引物名称*"
    worksheet["C12"] = "引物序列(5'to3')*"
    worksheet["D12"] = "每管OD值"
    worksheet["E12"] = "每管nmole值"
    worksheet["A13"] = "P001"
    worksheet["B13"] = "HBV"
    worksheet["C13"] = "ATGC"
    worksheet["A14"] = "P002"
    worksheet["B14"] = "HCV"
    worksheet["C14"] = "CGTA"
    worksheet["E14"] = 1
    excel_path = tmp_path / "default_od.xlsx"
    workbook.save(excel_path)

    changes = fill_default_od_when_quantity_missing(excel_path)

    assert len(changes) == 1
    assert changes[0]["row_number"] == 13
    updated = load_workbook(excel_path)
    try:
        worksheet = updated["订单表格"]
        assert worksheet["D13"].value == 2
        assert worksheet["D14"].value is None
    finally:
        updated.close()


def test_is_primer_order_excel_detects_primer_template(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    worksheet["A12"] = "引物ID"
    worksheet["B12"] = "引物名称*"
    worksheet["C12"] = "引物序列(5'to3')*"
    worksheet["D12"] = "5'修饰"
    worksheet["A13"] = "P001"
    worksheet["B13"] = "HBV"
    worksheet["C13"] = "ATGC"
    worksheet["D13"] = "5'FAM"
    excel_path = tmp_path / "primer.xlsx"
    workbook.save(excel_path)

    assert is_primer_order_excel(excel_path) is True


def test_is_primer_order_excel_rejects_non_primer_template(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    worksheet["A12"] = "引物ID"
    worksheet["B12"] = "引物名称*"
    worksheet["C12"] = "引物序列(5'to3')*"
    worksheet["A13"] = "P001"
    worksheet["B13"] = "其他业务"
    worksheet["C13"] = "说明"
    excel_path = tmp_path / "non_primer.xlsx"
    workbook.save(excel_path)

    assert is_primer_order_excel(excel_path) is False


def test_is_valid_excel_file_detects_corrupted_xlsx(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    worksheet["A12"] = "引物ID"
    worksheet["B12"] = "引物名称*"
    worksheet["C12"] = "引物序列(5'to3')*"
    worksheet["A13"] = "P001"
    worksheet["B13"] = "HBV"
    worksheet["C13"] = "ATGC"
    valid_path = tmp_path / "valid.xlsx"
    workbook.save(valid_path)

    broken_path = tmp_path / "broken.xlsx"
    broken_path.write_bytes(valid_path.read_bytes()[:128])

    assert is_valid_excel_file(valid_path) is True
    assert is_valid_excel_file(broken_path) is False
