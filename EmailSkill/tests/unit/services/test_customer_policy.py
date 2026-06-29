from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

from app.services.customer_policy import (
    find_salesperson_email_by_customer_unit,
    resolve_internal_cc_emails,
    sales_name_to_email,
    should_direct_synthesis_by_customer_unit,
)


def test_sales_name_to_email_uses_mapping() -> None:
    assert sales_name_to_email("何兴") == "hexing@dynegene.com"


def test_sales_name_to_email_returns_none_for_unknown_name() -> None:
    assert sales_name_to_email("未知销售") is None


def test_resolve_internal_cc_emails_returns_sales_and_business_owner() -> None:
    assert resolve_internal_cc_emails("栗烨") == ["liye@dynegene.com", "muwei@dynegene.com"]


def test_resolve_internal_cc_emails_maps_international_sales_to_zhengyuqing() -> None:
    assert resolve_internal_cc_emails("国外客户") == ["zhengyuqing@dynegene.com"]


def test_should_direct_synthesis_by_customer_unit_reads_policy(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet["A1"] = "客户单位"
    worksheet["B1"] = "引物/是否直接合成，不需客户邮件确认"
    worksheet["A2"] = "测试大学"
    worksheet["B2"] = "是"
    path = tmp_path / "sales.xlsx"
    workbook.save(path)

    assert should_direct_synthesis_by_customer_unit(path, "测试大学") is True


def test_find_salesperson_email_by_customer_unit_reads_guest_sheet(tmp_path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet["A2"] = "客户名称"
    worksheet["B2"] = "默认业务员"
    worksheet["A3"] = "测试大学"
    worksheet["B3"] = "何兴"
    path = tmp_path / "guest.xlsx"
    workbook.save(path)

    salesperson, email_addr = find_salesperson_email_by_customer_unit(path, "测试大学")

    assert salesperson == "何兴"
    assert email_addr == "hexing@dynegene.com"
