from __future__ import annotations

from pathlib import Path

import pytest

from openpyxl import Workbook

from app.services.delivery_eta_service import calculate_delivery_eta


def _build_rulebook(path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet["A1"] = "引物探针产品通用交期"
    worksheet["A2"] = "类别"
    worksheet["B2"] = "OD量"
    worksheet["C2"] = "当天订单总数（条）"
    worksheet["D2"] = "碱基数"
    worksheet["E2"] = "交期"
    worksheet["A11"] = "HPLC"
    worksheet["B11"] = "≤5OD"
    worksheet["C11"] = "≤48条"
    worksheet["D11"] = "<60nt"
    worksheet["E11"] = "2-4自然日"
    worksheet["B12"] = "≤10OD"
    worksheet["C12"] = "≤48条"
    worksheet["D12"] = "≥60nt"
    worksheet["E12"] = "3-5自然日"
    workbook.save(path)


def _build_order_excel(path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    headers = [
        "引物ID",
        "引物种类▼*",
        "引物名称*",
        "引物序列(5'to3')*",
        "5'修饰▼",
        "3'修饰▼",
        "碱基数",
        "纯化方式▼*",
        "分装管数",
        "每管OD值",
        "每管nmole值",
    ]
    for idx, value in enumerate(headers, start=1):
        worksheet.cell(12, idx).value = value

    sequences = [
        "ATTTTTTAGTTGGAATTTTTGGGTT",
        "TTTTGTTTTTGTGTTTTTTTTTTTGTC",
        "CAGGAAACAGCTATGACAAAC",
        "CATCCTGCTGCTATGCCTCATCTTCT",
        "TTGTGGTACTGCCTGATAGGGTGCT",
        "CCATCTCTCCTAGTCGCCGCCTGGTCA",
        "CTCTGCCAAACCATACATCATAACAT",
        "CCTGTCTCCTCTCAGCCCATTTCCCA",
        "ACATTCCTCAGTGCGGTGGTTG",
        "CTCCACACCCTCGCACCTTCCACAC",
    ]
    for row_index, sequence in enumerate(sequences, start=13):
        worksheet.cell(row_index, 3).value = f"P{row_index}"
        worksheet.cell(row_index, 4).value = sequence
        worksheet.cell(row_index, 8).value = "HPLC"
        worksheet.cell(row_index, 9).value = 2 if row_index <= 15 else 1
        worksheet.cell(row_index, 10).value = 1 if row_index <= 15 else None
        worksheet.cell(row_index, 11).value = None if row_index <= 15 else 1
    workbook.save(path)


def test_calculate_delivery_eta_matches_hplc_example(tmp_path: Path) -> None:
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    _build_rulebook(rag_dir / "NSD引物探针交货周期1111.xlsx")

    excel_path = tmp_path / "order.xlsx"
    _build_order_excel(excel_path)

    result = calculate_delivery_eta(
        excel_path=excel_path,
        rag_corpus_dir=rag_dir,
        default_eta_days=4,
    )

    assert result.category == "HPLC"
    assert result.total_order_count == 10
    assert result.total_bases == 250
    assert result.total_od_amount == 6.0
    assert result.eta_text == "3-5自然日"
    assert result.eta_days == 5
    assert result.matched_rule_row == 12


def test_calculate_delivery_eta_raises_when_rulebook_missing(tmp_path: Path) -> None:
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    excel_path = tmp_path / "order.xlsx"
    _build_order_excel(excel_path)

    with pytest.raises(RuntimeError, match="未找到交期规则文件"):
        calculate_delivery_eta(
            excel_path=excel_path,
            rag_corpus_dir=rag_dir,
            default_eta_days=4,
        )
