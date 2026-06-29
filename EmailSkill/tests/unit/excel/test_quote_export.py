from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from app.adapters.excel.quote_export import _snapshot_table_rows, cleanup_quote_excel, extract_quote_total_amount


def test_cleanup_quote_excel_renames_total_column(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet["A1"] = "产品"
    worksheet["B1"] = "限价后合计金额"
    worksheet["C1"] = "碱基单价"
    worksheet["A2"] = "p1"
    worksheet["B2"] = 12.5
    worksheet["C2"] = 1.2
    path = tmp_path / "quote.xlsx"
    workbook.save(path)

    result = cleanup_quote_excel(path)

    assert result.cleaned_path.exists()
    assert result.original_copy_path.exists()
    assert result.snapshot_path is not None
    assert result.snapshot_path.exists()
    assert result.snapshot_path.suffix.lower() == ".png"


def test_cleanup_quote_excel_removes_first_remark_marker_row_and_following_rows(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet["A1"] = "产品"
    worksheet["B1"] = "限价后合计金额"
    worksheet["C1"] = "碱基单价"
    worksheet["A2"] = "p1"
    worksheet["B2"] = 12.5
    worksheet["C2"] = 1.2
    worksheet["A3"] = "备注："
    worksheet["B3"] = "这行及之后应删除"
    worksheet["A4"] = "尾行"
    worksheet["B4"] = "不应保留"
    path = tmp_path / "quote_with_remark.xlsx"
    workbook.save(path)

    cleanup_quote_excel(path)

    cleaned = load_workbook(path)
    sheet = cleaned[cleaned.sheetnames[0]]
    assert sheet.max_row == 2
    assert sheet["A2"].value == "p1"

def test_cleanup_quote_excel_does_not_cut_on_plain_remark_text(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet["A1"] = "产品"
    worksheet["B1"] = "限价后合计金额"
    worksheet["A2"] = "p1"
    worksheet["B2"] = 12.5
    worksheet["A3"] = "备注"
    worksheet["B3"] = "普通备注标题不应触发裁剪"
    worksheet["A4"] = "尾行"
    worksheet["B4"] = "应保留"
    path = tmp_path / "quote_with_plain_remark.xlsx"
    workbook.save(path)

    cleanup_quote_excel(path)

    cleaned = load_workbook(path)
    sheet = cleaned[cleaned.sheetnames[0]]
    assert sheet.max_row == 4
    assert sheet["A4"].value == "尾行"


def test_cleanup_quote_excel_raises_when_snapshot_render_fails(monkeypatch, tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet["A1"] = "产品"
    worksheet["B1"] = "限价后合计金额"
    worksheet["A2"] = "p1"
    worksheet["B2"] = 12.5
    path = tmp_path / "quote_snapshot_fail.xlsx"
    workbook.save(path)

    monkeypatch.setattr(
        "app.adapters.excel.quote_export.render_quote_snapshot",
        lambda path: (_ for _ in ()).throw(RuntimeError("snapshot failed")),
    )

    with pytest.raises(RuntimeError, match="snapshot failed"):
        cleanup_quote_excel(path)


def test_extract_quote_total_amount_reads_total_marker(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet["A5"] = "总金额："
    worksheet["B5"] = 128.5
    path = tmp_path / "total.xlsx"
    workbook.save(path)

    assert extract_quote_total_amount(path) == "128.50"


def test_extract_quote_total_amount_raises_when_total_marker_missing(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet["A1"] = "产品"
    worksheet["B1"] = "合计金额"
    path = tmp_path / "missing_total.xlsx"
    workbook.save(path)

    with pytest.raises(RuntimeError, match="未在报价单中找到“总金额：”"):
        extract_quote_total_amount(path)


def test_snapshot_table_rows_keeps_all_effective_rows_and_columns(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    for column_index in range(1, 13):
        worksheet.cell(1, column_index).value = f"H{column_index}"
    for row_index in range(2, 47):
        worksheet.cell(row_index, 1).value = f"R{row_index}"
        worksheet.cell(row_index, 12).value = f"C12-{row_index}"
    path = tmp_path / "wide_tall_quote.xlsx"
    workbook.save(path)

    rows = _snapshot_table_rows(path)

    assert len(rows) == 46
    assert len(rows[0]) == 12
    assert rows[-1][0] == "R46"
    assert rows[-1][11] == "C12-46"
