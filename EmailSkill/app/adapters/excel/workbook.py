from __future__ import annotations

import os
from pathlib import Path
import shutil
import tempfile
from typing import Any
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError as XmlParseError

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from app.domain.models.autofix import FieldPatch
from app.utils.serialization import to_jsonable

PRIMARY_ORDER_SHEET_NAME = "订单表格"


def normalize_header_key(value: str) -> str:
    text = str(value or "").strip().lower()
    text = text.replace(" ", "").replace("\u3000", "").replace("_", "")
    text = text.replace("’", "'").replace("`", "'")
    text = text.replace("▼", "").replace("*", "").replace(":", "").replace("：", "")
    return text


ORDER_HEADER_ALIAS: dict[str, tuple[str, ...]] = {
    "订购日期": ("订购日期", "下单日期"),
    "客户姓名": ("客户姓名", "客户名称", "姓名"),
    "客户电话": ("客户电话", "联系电话"),
    "客户单位": ("客户单位", "单位"),
    "客户Email": ("客户Email", "客户邮箱", "email"),
    "收货人": ("收货人", "联系人"),
    "收货人电话": ("收货人电话", "收件人电话"),
    "收货地址": ("收货地址", "地址"),
    "发票抬头": ("发票抬头",),
    "订单号/ID": ("订单号/ID", "订单号", "订单id", "订单ID"),
}


HEADER_ALIAS: dict[str, tuple[str, ...]] = {
    "引物ID": ("引物ID", "引物id", "primerid", "primer_id"),
    "引物种类": ("引物种类", "引物种类▼", "引物类型", "primer_type"),
    "引物名称": ("引物名称", "引物名称*", "primer_name"),
    "引物序列": ("引物序列(5'to3')", "引物序列(5'to3')*", "引物序列", "sequence"),
    "5'修饰": ("5'修饰", "5’修饰", "5修饰", "5'修饰▼", "5’修饰▼"),
    "3'修饰": ("3'修饰", "3’修饰", "3修饰", "3'修饰▼", "3’修饰▼"),
    "纯化方式": ("纯化方式", "纯化方式▼", "纯化方式▼*", "纯化"),
    "碱基数": ("碱基数",),
    "每管OD值": ("每管OD值", "OD值", "od值", "每管od值", "od"),
    "每管nmole值": ("每管nmole值", "每管NMole值", "nmole值", "nmole"),
    "干粉/液体": ("干粉/液体", "干粉液体", "状态"),
    "溶解浓度(uM)": ("溶解浓度(uM)", "溶解浓度(um)", "溶解浓度", "浓度"),
}

ALIAS_TO_STANDARD: dict[str, str] = {}
for standard_name, aliases in HEADER_ALIAS.items():
    for alias in aliases:
        #### 既然都标准化了，为什么还要
        ALIAS_TO_STANDARD[normalize_header_key(alias)] = standard_name

ORDER_ALIAS_TO_STANDARD: dict[str, str] = {}
for standard_name, aliases in ORDER_HEADER_ALIAS.items():
    for alias in aliases:
        ORDER_ALIAS_TO_STANDARD[normalize_header_key(alias)] = standard_name


def canonical_column(name: str) -> str:
    return ALIAS_TO_STANDARD.get(normalize_header_key(name), str(name or "").strip())


def canonical_order_key(name: str) -> str:
    return ORDER_ALIAS_TO_STANDARD.get(normalize_header_key(name), str(name or "").strip())


def detect_header_row(ws) -> tuple[int, dict[str, int]]:
    best_row = 1
    best_score = -1
    best_map: dict[str, int] = {}
    required_keys = {"引物ID", "引物名称", "引物序列", "5'修饰", "3'修饰", "纯化方式"}

    for row_index in range(1, min(ws.max_row, 80) + 1):
        row_map: dict[str, int] = {}
        for column_index in range(1, ws.max_column + 1):
            cell_value = ws.cell(row_index, column_index).value
            if cell_value is None:
                continue
            name = canonical_column(str(cell_value).strip())
            if name and name not in row_map:
                row_map[name] = column_index
        score = len(required_keys.intersection(row_map.keys()))
        if "引物ID" in row_map:
            score += 100
        if score > best_score:
            best_score = score
            best_row = row_index
            best_map = row_map
    return best_row, best_map


def select_primary_worksheet(workbook) -> tuple[Any, str, int, dict[str, int]]:
    if PRIMARY_ORDER_SHEET_NAME not in workbook.sheetnames:
        raise RuntimeError(f"Excel 缺少目标工作表: {PRIMARY_ORDER_SHEET_NAME}")

    worksheet = workbook[PRIMARY_ORDER_SHEET_NAME]
    header_row, headers = detect_header_row(worksheet)
    return worksheet, worksheet.title, header_row, headers


def _looks_like_order_label(value: str) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    normalized = normalize_header_key(text)
    if normalized in ORDER_ALIAS_TO_STANDARD:
        return True
    keywords = ("客户", "订单", "订购", "收货", "电话", "邮箱", "email", "单位", "地址", "发票", "姓名", "id")
    return text.endswith((":","：")) or any(keyword in normalized for keyword in keywords)


def extract_document_context(ws, header_row: int) -> dict[str, Any]:
    document_context: dict[str, Any] = {}
    for row_index in range(1, max(1, header_row)):
        for column_index in range(1, ws.max_column):
            label = ws.cell(row_index, column_index).value
            if label is None or not _looks_like_order_label(str(label)):
                continue
            value = None
            for candidate_column in range(column_index + 1, min(ws.max_column, column_index + 3) + 1):
                candidate = ws.cell(row_index, candidate_column).value
                if candidate not in (None, ""):
                    value = candidate
                    break
            if value in (None, ""):
                continue
            document_context[canonical_order_key(str(label))] = value
    return document_context


def read_excel_context(excel_path: Path) -> tuple[int, dict[str, int], dict[int, dict[str, Any]], dict[str, Any], str]:
    '''
     读取 Excel 文件并提取其结构化数据和上下文信息
    
    该函数能够自动选择主工作表，识别表头，提取文档上下文（如订单信息），
    验证必要列的存在，并收集有效数据行，最终返回一个包含完整 Excel 数据信息的元组。
    
    '''
    workbook = load_workbook(excel_path)
    worksheet, sheet_name, header_row, headers = select_primary_worksheet(workbook)
    document_context = extract_document_context(worksheet, header_row)

    required_columns = ["引物ID", "引物名称", "引物序列"]
    missing = [column for column in required_columns if column not in headers]
    if missing:
        raise RuntimeError(f"未找到主表头或缺少关键列: {', '.join(missing)}")

    row_context: dict[int, dict[str, Any]] = {}
    name_column = headers.get("引物名称")
    sequence_column = headers.get("引物序列")

    for row_index in range(header_row + 1, worksheet.max_row + 1):
        name = str(worksheet.cell(row_index, name_column).value or "").strip() if name_column else ""
        sequence = str(worksheet.cell(row_index, sequence_column).value or "").strip() if sequence_column else ""
        if not (name or sequence):
            continue
        row_context[row_index] = {header: worksheet.cell(row_index, column_index).value for header, column_index in headers.items()}
    return header_row, headers, row_context, document_context, sheet_name


def _is_blank_cell(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def fill_default_od_when_quantity_missing(excel_path: Path, default_od: int | float = 2) -> list[dict[str, Any]]:
    workbook = load_workbook(excel_path)
    try:
        worksheet, sheet_name, header_row, headers = select_primary_worksheet(workbook)
        od_column = headers.get("每管OD值")
        nmole_column = headers.get("每管nmole值")
        name_column = headers.get("引物名称")
        sequence_column = headers.get("引物序列")
        if not od_column or not nmole_column:
            return []

        changes: list[dict[str, Any]] = []
        for row_index in range(header_row + 1, worksheet.max_row + 1):
            name = worksheet.cell(row_index, name_column).value if name_column else None
            sequence = worksheet.cell(row_index, sequence_column).value if sequence_column else None
            if _is_blank_cell(name) and _is_blank_cell(sequence):
                continue
            od_cell = worksheet.cell(row_index, od_column)
            nmole_cell = worksheet.cell(row_index, nmole_column)
            if not (_is_blank_cell(od_cell.value) and _is_blank_cell(nmole_cell.value)):
                continue
            old_value = od_cell.value
            od_cell.value = default_od
            changes.append(
                {
                    "sheet_name": sheet_name,
                    "row_number": row_index,
                    "column_name": "每管OD值",
                    "old_value": old_value,
                    "new_value": default_od,
                    "reason": "每管OD值和每管nmole值同时为空，默认补每管OD值=2",
                }
            )
        if changes:
            save_workbook_atomic(workbook, excel_path)
        return changes
    finally:
        workbook.close()


def is_primer_order_excel(excel_path: Path) -> bool:
    try:
        _, headers, row_context, _, _ = read_excel_context(excel_path)
    except Exception:
        return False
    if not row_context:
        return False
    primer_columns = {
        "引物种类",
        "5'修饰",
        "3'修饰",
        "纯化方式",
        "碱基数",
        "每管OD值",
        "每管nmole值",
        "干粉/液体",
        "溶解浓度(uM)",
    }
    return bool(primer_columns.intersection(headers))


def validate_patch(
    patch: FieldPatch,
    headers: dict[str, int],
    header_row: int,
    max_row: int,
    allowed_fields: set[str],
) -> tuple[bool, str]:
    column_name = canonical_column(patch.column_name)
    if patch.row_number <= header_row or patch.row_number > max_row:
        return False, "行号越界"
    if column_name not in headers:
        return False, "列名不存在"
    if allowed_fields and column_name not in allowed_fields:
        return False, "字段不在允许修改白名单"
    patch.column_name = column_name
    return True, ""


def apply_patches(
    excel_in: Path,
    excel_out: Path,
    patches: list[FieldPatch],
    allowed_fields: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    workbook = load_workbook(excel_in)
    worksheet, sheet_name, header_row, headers = select_primary_worksheet(workbook)

    applied: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for patch in patches:
        ok, reason = validate_patch(patch, headers, header_row, worksheet.max_row, allowed_fields)
        if not ok:
            rejected.append({"patch": patch.to_dict(), "reason": reason})
            continue
        column_index = headers[patch.column_name]
        old_value = worksheet.cell(patch.row_number, column_index).value
        if old_value == patch.new_value:
            rejected.append({"patch": patch.to_dict(), "reason": "新旧值相同"})
            continue
        worksheet.cell(patch.row_number, column_index).value = patch.new_value
        applied.append(
            {
                "sheet_name": sheet_name,
                "row_number": patch.row_number,
                "column_name": patch.column_name,
                "old_value": old_value,
                "new_value": patch.new_value,
                "reason": patch.reason,
                "confidence": patch.confidence,
            }
        )

    save_workbook_atomic(workbook, excel_out)
    workbook.close()
    return applied, rejected


def is_valid_excel_file(path: Path) -> bool:
    try:
        workbook = load_workbook(path)
        workbook.close()
    except (InvalidFileException, OSError, BadZipFile, KeyError, ValueError, XmlParseError):
        return False
    return True


def copy_excel_atomic(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=f"{dst.stem}_", suffix=dst.suffix, dir=dst.parent, delete=False) as handle:
        temp_path = Path(handle.name)
    try:
        shutil.copy2(src, temp_path)
        if not is_valid_excel_file(temp_path):
            raise RuntimeError(f"复制后的 Excel 非法: {temp_path}")
        os.replace(temp_path, dst)
        return dst
    finally:
        temp_path.unlink(missing_ok=True)


def save_workbook_atomic(workbook, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=f"{dst.stem}_", suffix=dst.suffix, dir=dst.parent, delete=False) as handle:
        temp_path = Path(handle.name)
    try:
        workbook.save(temp_path)
        if not is_valid_excel_file(temp_path):
            raise RuntimeError(f"写出的 Excel 非法: {temp_path}")
        os.replace(temp_path, dst)
        return dst
    finally:
        temp_path.unlink(missing_ok=True)
