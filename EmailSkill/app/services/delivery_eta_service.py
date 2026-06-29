from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from app.adapters.excel.workbook import read_excel_context


DELIVERY_RULEBOOK_FILENAME = "NSD引物探针交货周期1111.xlsx"


@dataclass
class DeliveryRule:
    category: str
    od_limit: int
    order_limit: int
    base_condition: str
    eta_text: str
    source_row: int


@dataclass
class DeliveryEtaResult:
    eta_days: int
    eta_text: str
    category: str
    total_order_count: int
    total_bases: int
    total_od_amount: float
    matched_rule_row: int | None


def _normalize_category(value: Any) -> str:
    text = str(value or "").strip().upper()
    aliases = {
        "CPAGE": "cPAGE",
        "C-PAGE": "cPAGE",
        "PAGE": "PAGE",
        "PAGE-NGS": "PAGE-NGS",
        "HPLC": "HPLC",
        "HPLC+": "HPLC+",
        "HPLC-NGS": "HPLC-NGS",
        "DSL": "DSL",
    }
    return aliases.get(text, str(value or "").strip())


def _normalize_eta_text(value: Any) -> str:
    return str(value or "").strip().replace(" ", "")


def _parse_upper_eta_days(eta_text: str) -> int:
    numbers = [int(item) for item in re.findall(r"\d+", eta_text)]
    if not numbers:
        raise RuntimeError(f"无法解析交期文本: {eta_text}")
    return max(numbers)


def _parse_limit(text: Any, *, suffix: str) -> int | None:
    raw = str(text or "").strip()
    match = re.search(r"≤\s*(\d+)\s*" + re.escape(suffix), raw)
    if match:
        return int(match.group(1))
    return None


def _matches_base_condition(total_bases: int, base_condition: str) -> bool:
    text = str(base_condition or "").strip().replace(" ", "")
    if text == "<60nt":
        return total_bases < 60
    if text == "≥60nt":
        return total_bases >= 60
    return False


def load_delivery_rules(rulebook_path: Path) -> list[DeliveryRule]:
    workbook = load_workbook(rulebook_path, data_only=True)
    worksheet = workbook[workbook.sheetnames[0]]
    rules: list[DeliveryRule] = []
    current_category = ""

    for row_index in range(3, worksheet.max_row + 1):
        category_cell = worksheet.cell(row_index, 1).value
        if category_cell not in (None, ""):
            category_text = str(category_cell).strip()
            if "通用的周期" in category_text or "入单当天" in category_text:
                break
            current_category = _normalize_category(category_text)
        if not current_category:
            continue

        od_limit = _parse_limit(worksheet.cell(row_index, 2).value, suffix="OD")
        order_limit = _parse_limit(worksheet.cell(row_index, 3).value, suffix="条")
        base_condition = str(worksheet.cell(row_index, 4).value or "").strip()
        eta_text = _normalize_eta_text(worksheet.cell(row_index, 5).value)
        if od_limit is None or order_limit is None or not base_condition or not eta_text:
            continue
        rules.append(
            DeliveryRule(
                category=current_category,
                od_limit=od_limit,
                order_limit=order_limit,
                base_condition=base_condition,
                eta_text=eta_text,
                source_row=row_index,
            )
        )
    return rules


def _safe_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(str(value).strip())
    except Exception:
        return None


def _calc_total_od_amount(row_context: dict[int, dict[str, Any]]) -> float:
    total = 0.0
    for row in row_context.values():
        od_value = _safe_float(row.get("每管OD值"))
        if od_value is None:
            continue
        split_count = _safe_float(row.get("分装管数")) or 1.0
        total += od_value * split_count
    return total


def _choose_categories(row_context: dict[int, dict[str, Any]]) -> list[str]:
    categories = [
        _normalize_category(row.get("纯化方式"))
        for row in row_context.values()
        if str(row.get("纯化方式") or "").strip()
    ]
    if not categories:
        return []
    counts = Counter(categories)
    most_common = counts.most_common()
    top_count = most_common[0][1]
    top_categories = [category for category, count in most_common if count == top_count]
    if len(top_categories) == 1:
        return top_categories
    return sorted(set(categories))


def _build_order_metrics(excel_path: Path) -> tuple[dict[int, dict[str, Any]], int, int, float, list[str]]:
    _, _, row_context, _, _ = read_excel_context(excel_path)
    total_order_count = len(row_context)
    total_bases = 0
    for row in row_context.values():
        sequence = str(row.get("引物序列") or "").strip()
        total_bases += len(re.sub(r"\s+", "", sequence))
    total_od_amount = _calc_total_od_amount(row_context)
    categories = _choose_categories(row_context)
    return row_context, total_order_count, total_bases, total_od_amount, categories


def _match_rule_for_category(
    *,
    category: str,
    total_order_count: int,
    total_bases: int,
    total_od_amount: float,
    rules: list[DeliveryRule],
) -> DeliveryRule | None:
    comparable_od = total_od_amount if total_od_amount > 0 else 10.0
    matched = [
        rule
        for rule in rules
        if rule.category == category
        and comparable_od <= rule.od_limit
        and total_order_count <= rule.order_limit
        and _matches_base_condition(total_bases, rule.base_condition)
    ]
    if matched:
        return sorted(matched, key=lambda item: (item.od_limit, item.order_limit, item.source_row))[0]
    return None


def _apply_order_volume_adjustment(*, category: str, total_order_count: int, eta_days: int, eta_text: str) -> tuple[int, str]:
    if total_order_count <= 48:
        return eta_days, eta_text
    if total_order_count <= 96:
        upper = eta_days
        lower = min(int(item) for item in re.findall(r"\d+", eta_text)) if re.findall(r"\d+", eta_text) else eta_days
        if category == "DSL":
            return upper + 1, f"{lower + 1}-{upper + 1}自然日" if lower != upper else f"{upper + 1}自然日"
        if "PAGE" in category.upper() or "HPLC" in category.upper():
            return upper + 2, f"{lower + 1}-{upper + 2}自然日"
    return eta_days, eta_text


def calculate_delivery_eta(
    *,
    excel_path: Path,
    rag_corpus_dir: Path,
    default_eta_days: int,
) -> DeliveryEtaResult:
    rulebook_path = rag_corpus_dir / DELIVERY_RULEBOOK_FILENAME
    if not rulebook_path.exists():
        raise RuntimeError(f"未找到交期规则文件: {rulebook_path}")

    rules = load_delivery_rules(rulebook_path)
    _, total_order_count, total_bases, total_od_amount, categories = _build_order_metrics(excel_path)
    if not rules or total_order_count <= 0:
        raise RuntimeError(
            f"无法计算交期: rules={len(rules)} total_order_count={total_order_count}"
        )

    matched_candidates: list[tuple[int, DeliveryRule, str]] = []
    for category in categories:
        rule = _match_rule_for_category(
            category=category,
            total_order_count=total_order_count,
            total_bases=total_bases,
            total_od_amount=total_od_amount,
            rules=rules,
        )
        if rule is None:
            continue
        eta_days = _parse_upper_eta_days(rule.eta_text)
        adjusted_eta_days, _ = _apply_order_volume_adjustment(
            category=category,
            total_order_count=total_order_count,
            eta_days=eta_days,
            eta_text=rule.eta_text,
        )
        matched_candidates.append((adjusted_eta_days, rule, category))

    if not matched_candidates:
        raise RuntimeError(
            "交期规则未命中: "
            f"categories={categories} total_order_count={total_order_count} total_bases={total_bases} total_od_amount={total_od_amount}"
        )

    final_eta_days, final_rule, final_category = sorted(
        matched_candidates,
        key=lambda item: (item[0], item[1].source_row),
    )[-1]
    _, final_eta_text = _apply_order_volume_adjustment(
        category=final_category,
        total_order_count=total_order_count,
        eta_days=_parse_upper_eta_days(final_rule.eta_text),
        eta_text=final_rule.eta_text,
    )
    return DeliveryEtaResult(
        eta_days=final_eta_days,
        eta_text=final_eta_text,
        category=final_category,
        total_order_count=total_order_count,
        total_bases=total_bases,
        total_od_amount=total_od_amount,
        matched_rule_row=final_rule.source_row,
    )
