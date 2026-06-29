from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from app.services.customer_revision_service import (
    apply_customer_patches_to_excel,
    detect_customer_revision_intent,
    extract_customer_patches,
    handle_customer_revision_loop,
    normalize_column_name,
    patch_payloads_to_patches,
)


def _write_order_excel(path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    headers = ["引物ID", "引物种类", "引物名称", "引物序列", "3'修饰", "每管OD值"]
    for column, header in enumerate(headers, start=1):
        worksheet.cell(12, column).value = header
    worksheet.cell(13, 1).value = "P1"
    worksheet.cell(13, 3).value = "name1"
    worksheet.cell(13, 4).value = "ATCG"
    worksheet.cell(14, 1).value = "P2"
    worksheet.cell(14, 3).value = "name2"
    worksheet.cell(14, 4).value = "ATCG"
    workbook.save(path)


def test_detect_customer_revision_intent() -> None:
    assert detect_customer_revision_intent("13:3'修饰:3'BHQ1") == "revision_request"
    assert detect_customer_revision_intent("需要修改一下") == "revision_request"
    assert detect_customer_revision_intent("修改没问题，可以继续") == "confirmed_ok"
    assert detect_customer_revision_intent("收到") == "unclear"


def test_extract_customer_patches_supports_aliases_and_separators() -> None:
    patches = extract_customer_patches("请修改 13：3‘修饰：3'BHQ1，14:每管OD:2; 15:OD值:1.5")

    assert [patch.row_number for patch in patches] == [13, 14, 15]
    assert [patch.column_name for patch in patches] == ["3'修饰", "每管OD值", "每管OD值"]
    assert patches[1].new_value == 2
    assert patches[2].new_value == 1.5
    assert normalize_column_name("3’修饰") == "3'修饰"


def test_handle_customer_revision_loop_uses_llm_for_natural_language(monkeypatch) -> None:
    monkeypatch.setenv("CUSTOMER_REVISION_LLM_API_KEY", "token")

    def fake_call_chat_json(**kwargs):
        return {
            "intent": "revision_request",
            "confidence": 0.93,
            "patches": [
                {"row_number": 13, "column_name": "3’修饰", "new_value": "3'BHQ1"},
                {"row_number": "14", "column_name": "每管OD", "new_value": "2"},
            ],
            "reason": "客户要求调整两处",
        }

    monkeypatch.setattr("app.services.customer_revision_service.call_chat_json", fake_call_chat_json)

    decision = handle_customer_revision_loop(
        {"body_text": "第13行3端修饰改成3'BHQ1，第14行OD调到2"},
        {"attachment_path": "/tmp/review.xlsx"},
    )

    patches = patch_payloads_to_patches(decision["patches"])
    assert decision["intent"] == "revision_request"
    assert decision["source"] == "llm"
    assert [(patch.row_number, patch.column_name, patch.new_value) for patch in patches] == [
        (13, "3'修饰", "3'BHQ1"),
        (14, "每管OD值", 2),
    ]


def test_handle_customer_revision_loop_defaults_to_local_vllm(monkeypatch) -> None:
    monkeypatch.delenv("CUSTOMER_REVISION_LLM_API_KEY", raising=False)
    monkeypatch.delenv("MES_FIX_LLM_API_KEY", raising=False)
    captured: dict[str, object] = {}

    def fake_call_chat_json(**kwargs):
        captured.update(kwargs)
        return {
            "intent": "confirmed_ok",
            "confidence": 0.9,
            "patches": [],
            "reason": "客户确认继续",
        }

    monkeypatch.setattr("app.services.customer_revision_service.call_chat_json", fake_call_chat_json)

    decision = handle_customer_revision_loop(
        {"body_text": "修改没问题，可以继续"},
        {"attachment_path": "/tmp/review.xlsx"},
    )

    assert decision["intent"] == "confirmed_ok"
    assert captured["api_key"] == "EMPTY"
    assert captured["api_url"] == "http://127.0.0.1:8000/v1/chat/completions"
    assert captured["model"] == "Qwen3.5-35B-A3B"


def test_handle_customer_revision_loop_returns_unclear_when_llm_fails(monkeypatch) -> None:
    monkeypatch.setenv("CUSTOMER_REVISION_LLM_API_KEY", "token")
    monkeypatch.setattr(
        "app.services.customer_revision_service.call_chat_json",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("llm unavailable")),
    )

    decision = handle_customer_revision_loop(
        {"body_text": "修改没问题，请继续"},
        {"latest_customer_excel_path": "/tmp/review.xlsx"},
    )

    assert decision["intent"] == "unclear"
    assert decision["source"] == "llm_unavailable"


def test_handle_customer_revision_loop_uses_patch_only_when_intent_unclear_but_llm_can_extract_patch(monkeypatch) -> None:
    monkeypatch.setenv("CUSTOMER_REVISION_LLM_API_KEY", "token")
    responses = iter(
        [
            {
                "intent": "unclear",
                "confidence": 0.61,
                "patches": [],
                "reason": "正文像补充说明",
            },
            {
                "patches": [
                    {"row_number": 13, "column_name": "3’修饰", "new_value": "3'BHQ1"},
                ]
            },
        ]
    )

    monkeypatch.setattr("app.services.customer_revision_service.call_chat_json", lambda **kwargs: next(responses))

    decision = handle_customer_revision_loop(
        {"body_text": "第13行的3端修饰改成3'BHQ1"},
        {"latest_customer_excel_path": "/tmp/review.xlsx"},
    )

    patches = patch_payloads_to_patches(decision["patches"])
    assert decision["intent"] == "revision_request"
    assert decision["source"] == "llm_patch_only"
    assert [(patch.row_number, patch.column_name, patch.new_value) for patch in patches] == [
        (13, "3'修饰", "3'BHQ1"),
    ]


def test_apply_customer_patches_to_excel_uses_base_file(tmp_path: Path) -> None:
    base_path = tmp_path / "quote_rev_0.xlsx"
    output_path = tmp_path / "quote_rev_1.xlsx"
    _write_order_excel(base_path)

    result = apply_customer_patches_to_excel(
        base_path,
        extract_customer_patches("13:3'修饰:3'BHQ1,14:每管OD:2"),
        output_path,
    )

    assert output_path.exists()
    assert len(result["applied_changes"]) == 2
    workbook = load_workbook(output_path)
    worksheet = workbook["订单表格"]
    assert worksheet.cell(13, 5).value == "3'BHQ1"
    assert worksheet.cell(14, 6).value == 2


def test_apply_customer_patches_to_excel_rejects_unknown_column(tmp_path: Path) -> None:
    base_path = tmp_path / "quote_rev_0.xlsx"
    output_path = tmp_path / "quote_rev_1.xlsx"
    _write_order_excel(base_path)

    with pytest.raises(RuntimeError, match="列名不存在"):
        apply_customer_patches_to_excel(
            base_path,
            extract_customer_patches("13:不存在列:abc"),
            output_path,
        )
