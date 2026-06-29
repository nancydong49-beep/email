from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from openpyxl import load_workbook

from app.domain.models.quote import CleanupResult


SNAPSHOT_FONT_SIZE = 18
SNAPSHOT_ROW_HEIGHT = 36
SNAPSHOT_CELL_PADDING_X = 12
SNAPSHOT_CELL_PADDING_Y = 8
SNAPSHOT_BORDER_COLOR = "#D9DDE6"
SNAPSHOT_HEADER_BG = "#EAF2FF"
SNAPSHOT_BODY_BG = "#FFFFFF"
SNAPSHOT_TEXT_COLOR = "#222222"
SNAPSHOT_BG = "#F7F9FC"


def _is_preview_cutoff_marker(value: object) -> bool:
    text = str(value or "").strip()
    return "备注：" in text or "备注:" in text


def _load_snapshot_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/arphic/ukai.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except Exception:
            continue
    return ImageFont.load_default()


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value).strip()


def _snapshot_table_rows(path: Path) -> list[list[str]]:
    workbook = load_workbook(path, data_only=True)
    try:
        worksheet = workbook[workbook.sheetnames[0]]
        rows: list[list[str]] = []
        max_col_seen = 0
        for row in worksheet.iter_rows(min_row=1, max_row=worksheet.max_row, max_col=worksheet.max_column):
            values = [_cell_text(cell.value) for cell in row]
            if not any(values):
                continue
            last_non_empty_index = max(
                (index for index, value in enumerate(values, start=1) if value),
                default=0,
            )
            if last_non_empty_index <= 0:
                continue
            max_col_seen = max(max_col_seen, last_non_empty_index)
            rows.append(values)
        if not rows:
            return []
        trimmed = [row[:max_col_seen] for row in rows]
        return trimmed
    finally:
        workbook.close()


def render_quote_snapshot(path: Path) -> Path | None:
    rows = _snapshot_table_rows(path)
    if not rows:
        return None

    font = _load_snapshot_font(SNAPSHOT_FONT_SIZE)
    dummy = Image.new("RGB", (32, 32), SNAPSHOT_BG)
    draw = ImageDraw.Draw(dummy)

    col_count = max(len(row) for row in rows)
    normalized_rows = [row + [""] * (col_count - len(row)) for row in rows]
    col_widths: list[int] = []
    for col_index in range(col_count):
        max_width = 120
        for row in normalized_rows:
            bbox = draw.textbbox((0, 0), row[col_index] or " ", font=font)
            text_width = bbox[2] - bbox[0]
            max_width = min(max(max_width, text_width + SNAPSHOT_CELL_PADDING_X * 2), 320)
        col_widths.append(max_width)

    table_width = sum(col_widths)
    table_height = len(normalized_rows) * SNAPSHOT_ROW_HEIGHT
    margin = 18
    image = Image.new("RGB", (table_width + margin * 2, table_height + margin * 2), SNAPSHOT_BG)
    draw = ImageDraw.Draw(image)

    y = margin
    for row_index, row in enumerate(normalized_rows):
        x = margin
        for col_index, value in enumerate(row):
            cell_width = col_widths[col_index]
            fill = SNAPSHOT_HEADER_BG if row_index == 0 else SNAPSHOT_BODY_BG
            draw.rectangle(
                [(x, y), (x + cell_width, y + SNAPSHOT_ROW_HEIGHT)],
                fill=fill,
                outline=SNAPSHOT_BORDER_COLOR,
                width=1,
            )
            text = value or ""
            bbox = draw.textbbox((0, 0), text, font=font)
            text_height = bbox[3] - bbox[1]
            text_y = y + max((SNAPSHOT_ROW_HEIGHT - text_height) // 2, SNAPSHOT_CELL_PADDING_Y)
            draw.text((x + SNAPSHOT_CELL_PADDING_X, text_y), text, fill=SNAPSHOT_TEXT_COLOR, font=font)
            x += cell_width
        y += SNAPSHOT_ROW_HEIGHT

    output_path = path.with_name(f"{path.stem}_snapshot.png")
    image.save(output_path, format="PNG")
    return output_path


def cleanup_quote_excel(path: Path) -> CleanupResult:
    '''
    对报价单进行字段清洗
    '''
    original_copy = path.with_name(f"{path.stem}_原始文件{path.suffix}")
    shutil.copy2(path, original_copy)

    workbook = load_workbook(path)
    worksheet = workbook[workbook.sheetnames[0]]

    header_row = None
    for row_index in range(1, min(worksheet.max_row, 60) + 1):
        row_values = [worksheet.cell(row_index, column_index).value for column_index in range(1, worksheet.max_column + 1)]
        row_text = {str(value).strip() for value in row_values if value is not None and str(value).strip()}
        # 将找到的行设置为表头行
        if "限价后合计金额" in row_text:
            header_row = row_index
            break
    if header_row is None:
        raise RuntimeError("未找到表头“限价后合计金额”，无法执行字段清洗")

    header_map: dict[str, int] = {}
    for column_index in range(1, worksheet.max_column + 1):
        ### 获取表头行的值，并建立表头名称到列索引的映射关系
        value = worksheet.cell(header_row, column_index).value
        if value is None:
            continue
        text = str(value).strip()
        if text:
            header_map[text] = column_index

    to_delete = ["碱基单价", "碱基总价", "修饰费", "防污染工艺费", "报告费", "合计金额"]
    ###从大到小的删除列，这样的目的是为了避免删除列后，列索引变化导致的错误
    columns = sorted([header_map[name] for name in to_delete if name in header_map], reverse=True)
    for column_index in columns:
        worksheet.delete_cols(column_index, 1)

    for column_index in range(1, worksheet.max_column + 1):
        value = worksheet.cell(header_row, column_index).value
        ### 重命名表头“限价后合计金额”为“合计金额”
        if isinstance(value, str) and value.strip() == "限价后合计金额":
            worksheet.cell(header_row, column_index).value = "合计金额"
            break

    remark_row = None
    for row_index in range(1, worksheet.max_row + 1):
        for column_index in range(1, worksheet.max_column + 1):
            value = worksheet.cell(row_index, column_index).value
            if _is_preview_cutoff_marker(value):
                remark_row = row_index
                break
        if remark_row is not None:
            break

    if remark_row is not None and remark_row <= worksheet.max_row:
        delete_count = worksheet.max_row - remark_row + 1
        worksheet.delete_rows(remark_row, delete_count)

    workbook.save(path)
    snapshot_path = render_quote_snapshot(path)
    return CleanupResult(cleaned_path=path, original_copy_path=original_copy, snapshot_path=snapshot_path)


def extract_quote_total_amount(path: Path) -> str:
    ### 从报价单中提取总金额
    workbook = load_workbook(path, data_only=True)
    worksheet = workbook[workbook.sheetnames[0]]

    for row_index in range(1, min(worksheet.max_row, 120) + 1):
        for column_index in range(1, min(worksheet.max_column, 40) + 1):
            value = worksheet.cell(row_index, column_index).value
            if isinstance(value, str) and value.strip() == "总金额：":
                amount = worksheet.cell(row_index, column_index + 1).value
                if amount is None:
                    continue
                try:
                    return f"{float(str(amount).replace(',', '')):.2f}"
                except Exception:
                    return str(amount).strip()
    raise RuntimeError("未在报价单中找到“总金额：”，无法提取总金额")
