from __future__ import annotations
from pathlib import Path
from typing import Optional

from openpyxl import load_workbook

from app.utils.normalizers import norm_customer_name


SALES_NAME_TO_LOCALPART = {
    "何兴": "hexing",
    "刘垒": "liulei",
    "刘增玮": "liuzengwei",
    "刘孟开": "liumengkai",
    "刘晓芳": "liuxiaofang",
    "刘菊梅": "liujumei",
    "宋明志": "songmingzhi",
    "张满仓": "zhangmancang",
    "张远": "zhangyuan",
    "徐慧萍": "xuhuiping",
    "李祉缓": "lizhihuan",
    "杨燕青": "yangyanqing",
    "栗烨": "liye",
    "沈子刚": "shenzigang",
    "穆薇": "muwei",
    "沐婷婷": "mutingting",
    "王星雨": "wangxingyu",
    "王清叡": "wangqingrui",
    "董莎莎": "dongshasha",
    "赖明灿": "laimingcan",
    "陈云峰": "chenyunfeng",
    "陈轶群": "chenyiqun",
    "谢秋姣": "xieqiujiao",
    "郑宇晴": "zhengyuqing",
    "孙天祥": "sunxiaoxiang",
}

SALES_TO_BUSINESS_OWNER = {
    "栗烨": "穆薇",
    "刘增玮": "穆薇",
    "李祉缓": "穆薇",
    "刘菊梅": "沐婷婷",
    "沈子刚": "沐婷婷",
    "赖明灿": "沐婷婷",
    "谢秋姣": "王星雨",
    "张远": "王星雨",
    "刘晓芳": "王星雨",
    "国外客户": "郑宇晴",
    "董莎莎": "孙天祥",
}


def sales_name_to_email(name: str, domain: str = "dynegene.com") -> Optional[str]:
    normalized = (name or "").strip()
    if not normalized:
        return None
    local_part = SALES_NAME_TO_LOCALPART.get(normalized)
    if not local_part:
        return None
    return f"{local_part}@{domain}"


def resolve_internal_cc_emails(sales_name: str, domain: str = "dynegene.com") -> list[str]:
    normalized_sales = str(sales_name or "").strip()
    if not normalized_sales:
        return []
    business_owner = SALES_TO_BUSINESS_OWNER.get(normalized_sales)
    cc_candidates = [
        sales_name_to_email(normalized_sales, domain=domain),
        sales_name_to_email(business_owner or "", domain=domain),
    ]
    deduped: list[str] = []
    for email_addr in cc_candidates:
        if email_addr and email_addr not in deduped:
            deduped.append(email_addr)
    return deduped


def should_direct_synthesis_by_customer_unit(sales_list_path: Path, customer_unit: str) -> Optional[bool]:
    if not sales_list_path.exists():
        return None
    workbook = load_workbook(sales_list_path, data_only=True)
    worksheet = workbook[workbook.sheetnames[0]]
    headers = {
        str(worksheet.cell(1, column).value).strip(): column
        for column in range(1, worksheet.max_column + 1)
        if worksheet.cell(1, column).value not in (None, "")
    }
    customer_column = headers.get("客户单位") or headers.get("客户名称")
    policy_column = headers.get("引物/是否直接合成，不需客户邮件确认")
    if not customer_column or not policy_column:
        return None

    target = norm_customer_name(customer_unit)
    if not target:
        return None

    fuzzy_value: Optional[str] = None
    for row_index in range(2, worksheet.max_row + 1):
        customer = worksheet.cell(row_index, customer_column).value
        policy = worksheet.cell(row_index, policy_column).value
        if customer in (None, "") or policy in (None, ""):
            continue
        current_name = norm_customer_name(str(customer))
        current_value = str(policy).strip()
        if current_name == target:
            return current_value == "是"
        if fuzzy_value is None and (target in current_name or current_name in target):
            fuzzy_value = current_value
    if fuzzy_value is None:
        return None
    return fuzzy_value == "是"


def find_salesperson_email_by_customer_unit(guest_message_path: Path, customer_unit: str) -> tuple[Optional[str], Optional[str]]:
    if not guest_message_path.exists():
        return None, None
    workbook = load_workbook(guest_message_path, data_only=True)
    worksheet = workbook[workbook.sheetnames[0]]
    headers = {
        str(worksheet.cell(2, column).value).strip(): column
        for column in range(1, worksheet.max_column + 1)
        if worksheet.cell(2, column).value not in (None, "")
    }
    sales_column = headers.get("默认业务员")
    customer_column = headers.get("客户名称")
    if not sales_column or not customer_column:
        return None, None

    target = norm_customer_name(customer_unit)
    if not target:
        return None, None

    best_sales: Optional[str] = None
    for row_index in range(3, worksheet.max_row + 1):
        customer_name = worksheet.cell(row_index, customer_column).value
        sales_name = worksheet.cell(row_index, sales_column).value
        if not customer_name or not sales_name:
            continue
        normalized_customer = norm_customer_name(str(customer_name))
        normalized_sales = str(sales_name).strip()
        if normalized_customer == target:
            return normalized_sales, sales_name_to_email(normalized_sales)
        if not best_sales and (target in normalized_customer or normalized_customer in target):
            best_sales = normalized_sales

    if best_sales:
        return best_sales, sales_name_to_email(best_sales)
    return None, None
