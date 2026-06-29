from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from openpyxl import Workbook

from app.core.settings import ExcelAutofixSettings
from app.domain.models.autofix import StructuredError
from app.services.excel_review_service import run_excel_review_pipeline


def _llm_payload_with_suggestions(*suggestions: dict) -> dict:
    return {
        "review_status": "approved",
        "summary": "ok",
        "suggestions": list(suggestions),
        "issues": [],
    }


def _create_valid_input_excel(path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    worksheet["A12"] = "引物ID"
    worksheet["B12"] = "引物名称*"
    worksheet["C12"] = "引物序列(5'to3')*"
    worksheet["A13"] = "P001"
    worksheet["B13"] = "TEST"
    worksheet["C13"] = "ATGC"
    workbook.save(path)


def test_run_excel_review_pipeline_uses_overlapping_five_row_windows(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    rulebook_path = tmp_path / "review_rules.yaml"
    rulebook_path.write_text(
        """
version: 1
pipeline:
  grouping:
    key_columns: ["客户单位"]
    small_group_max_rows: 5
    large_group:
      window_size: 5
      overlap: 2
  review:
    auto_apply_confidence_threshold: 0.92
  rag_ingestion:
    embedding_columns: ["引物名称", "引物序列"]
    metadata_columns: ["客户单位"]
    excluded_columns: []
    sensitive_columns: {}
column_rules: []
row_rules:
  - id: row-hplc
    severity: high
    message: 修饰列非空时纯化方式必须为HPLC
    when:
      any_not_empty: ["5'修饰", "3'修饰"]
    assert:
      column: 纯化方式
      equals: HPLC
    suggest:
      value: HPLC
      action: auto_fix
      confidence: 0.99
cross_row_rules: []
global_rules: []
        """.strip(),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            2,
            {"客户单位": 1, "引物名称": 2, "引物序列": 3, "5'修饰": 4, "纯化方式": 5},
            {
                row_number: {
                    "客户单位": "广州国家实验室",
                    "引物名称": f"P{row_number}",
                    "引物序列": "ATCG",
                    "5'修饰": "5'FAM",
                    "纯化方式": "PAGE",
                }
                for row_number in range(3, 10)
            },
            {"客户单位": "广州国家实验室"},
            "Sheet1",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("广州国家实验室", "李老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")
    monkeypatch.setattr(
        "app.services.excel_review_service.call_chat_json",
        lambda **kwargs: _llm_payload_with_suggestions(
            {
                "row_number": 3,
                "column_name": "纯化方式",
                "suggested_value": "HPLC",
                "reason": "LLM建议修正",
                "confidence": 0.99,
                "action": "auto_fix",
                "source_rule_ids": ["rag-rule"],
            }
        ),
    )

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        review_rulebook_path=rulebook_path,
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    assert result["status"] == "success"
    assert Path(result["output_file"]).parent == output_dir / "广州国家实验室"
    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    review_blocks = audit["review_blocks"]
    assert len(review_blocks) == 2
    assert review_blocks[0]["row_numbers"] == [3, 4, 5, 6, 7]
    assert review_blocks[1]["row_numbers"] == [6, 7, 8, 9]
    assert audit["auto_apply_suggestions"]
    assert result["global_review"]["status"] == "approved"
    assert result["global_review"]["source"] == "disabled"


def test_run_excel_review_pipeline_ignores_global_rules(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    rulebook_path = tmp_path / "review_rules.yaml"
    rulebook_path.write_text(
        """
version: 1
pipeline:
  grouping:
    key_columns: ["客户单位"]
    small_group_max_rows: 5
    large_group:
      window_size: 5
      overlap: 2
  review:
    auto_apply_confidence_threshold: 0.92
  rag_ingestion:
    embedding_columns: ["引物名称"]
    metadata_columns: ["客户单位"]
    excluded_columns: []
    sensitive_columns: {}
column_rules:
  - id: col-5mod-uppercase
    column: 5'修饰
    when:
      not_empty: true
    normalize:
      - uppercase
    action:
      on_change: auto_fix
      confidence: 0.99
row_rules: []
cross_row_rules: []
global_rules:
  - id: global-unique-primer-id
    type: unique_by
    columns: ["引物ID"]
    severity: blocker
    message: 全表范围内引物ID必须唯一
        """.strip(),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            2,
            {"客户单位": 1, "引物ID": 2, "5'修饰": 3},
            {
                3: {"客户单位": "TEST", "引物ID": None, "5'修饰": "5'fam"},
                4: {"客户单位": "TEST", "引物ID": None, "5'修饰": "5'cy5"},
            },
            {"客户单位": "TEST"},
            "Sheet1",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "")

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        review_rulebook_path=rulebook_path,
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    assert result["status"] == "success"
    assert result["global_review"]["status"] == "approved"
    assert result["global_review"]["source"] == "disabled"


def test_run_excel_review_pipeline_fills_primer_type_from_sequence(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            2,
            {"客户单位": 1, "引物种类": 2, "引物序列": 3},
            {
                19: {"客户单位": "TEST", "引物种类": None, "引物序列": "CTCCACACCCTCGCACCTTCCACAC"},
            },
            {"客户单位": "TEST"},
            "Sheet1",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")
    monkeypatch.setattr(
        "app.services.excel_review_service.call_chat_json",
        lambda **kwargs: _llm_payload_with_suggestions(
            {
                "row_number": 19,
                "column_name": "引物种类",
                "suggested_value": "DNA",
                "reason": "根据序列判断应为DNA",
                "confidence": 0.98,
                "action": "auto_fix",
                "source_rule_ids": ["rag-rule"],
            }
        ),
    )

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    suggestions = audit["all_suggestions"]
    assert any(
        item["row_number"] == 19 and item["column_name"] == "引物种类" and item["suggested_value"] == "DNA"
        for item in suggestions
    )


def test_run_excel_review_pipeline_fills_primer_type_rna_when_sequence_contains_u(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            2,
            {"客户单位": 1, "引物种类": 2, "引物序列": 3},
            {
                19: {"客户单位": "TEST", "引物种类": None, "引物序列": "AUCGAUCG"},
            },
            {"客户单位": "TEST"},
            "Sheet1",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")
    monkeypatch.setattr(
        "app.services.excel_review_service.call_chat_json",
        lambda **kwargs: _llm_payload_with_suggestions(
            {
                "row_number": 19,
                "column_name": "引物种类",
                "suggested_value": "RNA",
                "reason": "根据序列判断应为RNA",
                "confidence": 0.98,
                "action": "auto_fix",
                "source_rule_ids": ["rag-rule"],
            }
        ),
    )

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    suggestions = audit["all_suggestions"]
    assert any(
        item["row_number"] == 19 and item["column_name"] == "引物种类" and item["suggested_value"] == "RNA"
        for item in suggestions
    )


def test_run_excel_review_pipeline_does_not_guess_primer_type_for_mixed_t_u_sequence(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            2,
            {"客户单位": 1, "引物种类": 2, "引物序列": 3},
            {
                19: {"客户单位": "TEST", "引物种类": None, "引物序列": "ATUCG"},
            },
            {"客户单位": "TEST"},
            "Sheet1",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")
    monkeypatch.setattr(
        "app.services.excel_review_service.call_chat_json",
        lambda **kwargs: _llm_payload_with_suggestions(),
    )

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    suggestions = audit["all_suggestions"]
    assert not any(item["row_number"] == 19 and item["column_name"] == "引物种类" for item in suggestions)


def test_run_excel_review_pipeline_does_not_apply_programmatic_fixes_without_llm(monkeypatch, tmp_path: Path) -> None:
    class FakeArrayFormula:
        pass

    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            12,
            {"引物序列": 1, "碱基数": 2, "干粉/液体": 3, "溶解浓度(uM)": 4, "每管OD值": 5, "每管nmole值": 6},
            {
                13: {
                    "引物序列": "ATTTTTTAGTTGGAATTTTTGGGTT",
                    "碱基数": None,
                    "干粉/液体": "液体",
                    "溶解浓度(uM)": None,
                    "每管OD值": None,
                    "每管nmole值": None,
                },
                22: {
                    "引物序列": "CTCCACACCCTCGCACCTTCCACAC",
                    "碱基数": FakeArrayFormula(),
                    "干粉/液体": None,
                    "溶解浓度(uM)": None,
                    "每管OD值": None,
                    "每管nmole值": 1,
                },
            },
            {"客户单位": "TEST"},
            "Sheet1",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "")

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    assert audit["all_suggestions"] == []


def test_run_excel_review_pipeline_ignores_mes_noop_suggestions(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            12,
            {"引物名称": 1, "引物序列": 2, "每管nmole值": 3},
            {
                22: {
                    "引物名称": "3ARMS-P",
                    "引物序列": "CTCCACACCCTCGCACCTTCCACAC",
                    "每管nmole值": 1,
                },
            },
            {"客户单位": "东华大学"},
            "订单表格",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("东华大学", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")
    monkeypatch.setattr(
        "app.services.excel_review_service.call_chat_json",
        lambda **kwargs: {
            "review_status": "manual_review",
            "summary": "MES提示已按规则处理，但值无需变化",
            "suggestions": [
                {
                    "row_number": 22,
                    "column_name": "引物序列",
                    "suggested_value": "CTCCACACCCTCGCACCTTCCACAC",
                    "reason": "MES提示 RNA 序列中的 T 已按 U 处理，但当前值无需修改",
                    "confidence": 0.5,
                    "action": "manual_review",
                    "source_rule_ids": ["mes_validation"],
                }
            ],
            "issues": [],
        },
    )

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        structured_errors=[
            StructuredError(
                row_number=22,
                column_name="引物序列",
                error_type="mes_validation",
                raw_message="RNA序列中的碱基T已按U处理",
            )
        ],
        auto_apply=True,
        settings=ExcelAutofixSettings(),
    )

    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    assert result["status"] == "success"
    assert result["manual_review_count"] == 0
    assert audit["all_suggestions"] == []
    assert audit["manual_review_suggestions"] == []


def test_run_excel_review_pipeline_does_not_fill_od_when_existing_od_is_present(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            12,
            {"引物序列": 1, "碱基数": 2, "每管OD值": 3, "每管nmole值": 4},
            {
                13: {
                    "引物序列": "ATTT",
                    "碱基数": 4,
                    "每管OD值": 1,
                    "每管nmole值": None,
                },
            },
            {"客户单位": "TEST"},
            "订单表格",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "")

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    assert not any(item["column_name"] == "每管OD值" for item in audit["all_suggestions"])


def test_run_excel_review_pipeline_honors_runtime_override_settings(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            2,
            {"客户单位": 1, "引物名称": 2, "纯化方式": 3},
            {
                13: {"客户单位": "TEST", "引物名称": "P1", "纯化方式": "PAGE"},
            },
            {"客户单位": "TEST"},
            "Sheet1",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")
    monkeypatch.setattr(
        "app.services.excel_review_service.call_chat_json",
        lambda **kwargs: _llm_payload_with_suggestions(
            {
                "row_number": 13,
                "column_name": "纯化方式",
                "suggested_value": "HPLC",
                "reason": "LLM建议修正",
                "confidence": 0.85,
                "action": "auto_fix",
                "source_rule_ids": ["rag-rule"],
            }
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.apply_patches",
        lambda **kwargs: (
            [
                {
                    "row_number": 13,
                    "column_name": "纯化方式",
                    "old_value": "PAGE",
                    "new_value": "HPLC",
                }
            ],
            [],
        ),
    )
    monkeypatch.setattr("app.services.excel_review_service.is_valid_excel_file", lambda path: True)

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        auto_apply=True,
        allowed_fields=["纯化方式"],
        min_llm_confidence=0.8,
        rag_top_k=2,
        max_retries=3,
        settings=ExcelAutofixSettings(),
    )

    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    assert result["applied_change_count"] >= 1
    assert audit["applied_changes"][0]["column_name"] == "纯化方式"
    assert result["effective_settings"]["allowed_fields"] == ["纯化方式"]
    assert result["effective_settings"]["min_llm_confidence"] == 0.8
    assert result["effective_settings"]["rag_top_k"] == 2
    assert result["effective_settings"]["max_retries"] == 3


def test_run_excel_review_pipeline_prevents_llm_from_overriding_explicit_protected_fields(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            2,
            {"客户单位": 1, "溶解浓度(uM)": 2, "5'修饰": 3, "引物序列": 4},
            {
                19: {"客户单位": "TEST", "溶解浓度(uM)": 100, "5'修饰": "5'FAM", "引物序列": "ATCG"},
            },
            {"客户单位": "TEST"},
            "Sheet1",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")
    monkeypatch.setattr(
        "app.services.excel_review_service.call_chat_json",
        lambda **kwargs: _llm_payload_with_suggestions(
            {
                "row_number": 19,
                "column_name": "溶解浓度(uM)",
                "suggested_value": 10,
                "reason": "默认浓度应为10",
                "confidence": 0.99,
                "action": "auto_fix",
                "source_rule_ids": ["llm-rule"],
            },
        ),
    )

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    assert not any(item["column_name"] == "溶解浓度(uM)" and item["action"] == "auto_fix" for item in audit["auto_apply_suggestions"])
    assert any(item["column_name"] == "溶解浓度(uM)" and item["action"] == "manual_review" for item in audit["manual_review_suggestions"])


def test_run_excel_review_pipeline_only_calls_llm_for_blocks_with_structured_errors(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            12,
            {"引物序列": 1, "碱基数": 2, "5'修饰": 5},
            {
                13: {"引物序列": "ATCG", "碱基数": None, "5'修饰": "5'FAM"},
                14: {"引物序列": "ATCG", "碱基数": None, "5'修饰": "5'FAM"},
                15: {"引物序列": "ATCG", "碱基数": None, "5'修饰": "5'FAM"},
                16: {"引物序列": "ATCG", "碱基数": None, "5'修饰": "5'FAM"},
                17: {"引物序列": "ATCG", "碱基数": None, "5'修饰": "5'FAM"},
                18: {"引物序列": "ATCG", "碱基数": None, "5'修饰": "5'FAM"},
            },
            {"客户单位": "TEST"},
            "Sheet1",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")

    llm_calls: list[dict] = []

    def fake_call_chat_json(**kwargs):
        llm_calls.append(kwargs)
        return _llm_payload_with_suggestions()

    monkeypatch.setattr("app.services.excel_review_service.call_chat_json", fake_call_chat_json)

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        structured_errors=[
            StructuredError(row_number=18, column_name="5'修饰", error_type="mes_validation", raw_message="修饰类型不正确")
        ],
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    assert result["status"] == "success"
    assert len(llm_calls) == 1
    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    assert not any(item["source"] == "deterministic_rule" for item in audit["all_suggestions"])


def test_run_excel_review_pipeline_uses_review_batch_size_for_parallel_llm_calls(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            12,
            {"客户单位": 1, "引物名称": 2, "引物序列": 3, "5'修饰": 4, "纯化方式": 5},
            {
                row_number: {
                    "客户单位": "TEST",
                    "引物名称": f"P{row_number}",
                    "引物序列": "ATCG",
                    "5'修饰": "5'FAM",
                    "纯化方式": "PAGE",
                }
                for row_number in range(13, 24)
            },
            {"客户单位": "TEST"},
            "Sheet1",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")

    lock = threading.Lock()
    state = {"active": 0, "max_active": 0}

    def fake_call_chat_json(**kwargs):
        with lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        time.sleep(0.05)
        with lock:
            state["active"] -= 1
        return _llm_payload_with_suggestions()

    monkeypatch.setattr("app.services.excel_review_service.call_chat_json", fake_call_chat_json)

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        auto_apply=False,
        settings=ExcelAutofixSettings(review_batch_size=2),
    )

    assert result["status"] == "success"
    assert state["max_active"] == 2


def test_run_excel_review_pipeline_targeted_stage_prefers_llm_for_clear_mes_errors(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            12,
            {"5'修饰": 5, "引物序列": 6},
            {13: {"5'修饰": "5'FAM", "引物序列": "ATCG"}},
            {"客户单位": "TEST"},
            "订单表格",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")

    llm_calls: list[dict] = []

    def fake_call_chat_json(**kwargs):
        llm_calls.append(kwargs)
        return _llm_payload_with_suggestions(
            {
                "row_number": 13,
                "column_name": "5'修饰",
                "suggested_value": "5'6-FAM",
                "reason": "MES 明确报错且 RAG 命中修正口径",
                "confidence": 0.99,
                "action": "auto_fix",
                "source_rule_ids": ["mes-5fam-fix"],
            }
        )

    monkeypatch.setattr("app.services.excel_review_service.call_chat_json", fake_call_chat_json)

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        structured_errors=[
            StructuredError(
                row_number=13,
                column_name="5'修饰",
                error_type="mes_validation",
                raw_message="该5'修饰不存在：5'FAM",
            )
        ],
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    assert len(llm_calls) == 1
    assert any(
        item["row_number"] == 13
        and item["column_name"] == "5'修饰"
        and item["suggested_value"] == "5'6-FAM"
        and item["source"] == "llm"
        for item in audit["auto_apply_suggestions"]
    )
    assert not any(item["source"] == "deterministic_rule" for item in audit["all_suggestions"])


def test_run_excel_review_pipeline_targeted_stage_applies_clear_mes_error_mappings_with_llm(
    monkeypatch, tmp_path: Path
) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            12,
            {"5'修饰": 5, "干粉/液体": 12, "溶解浓度(uM)": 13, "引物序列": 6},
            {
                13: {"5'修饰": "5'FAM", "干粉/液体": "液体", "溶解浓度(uM)": None, "引物序列": "ATCG"},
            },
            {"客户单位": "TEST"},
            "订单表格",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")

    llm_calls: list[dict] = []

    def fake_call_chat_json(**kwargs):
        llm_calls.append(kwargs)
        return _llm_payload_with_suggestions(
            {
                "row_number": 13,
                "column_name": "5'修饰",
                "suggested_value": "5'6-FAM",
                "reason": "MES 明确报错且 RAG 命中修正口径",
                "confidence": 0.99,
                "action": "auto_fix",
                "source_rule_ids": ["mes-5fam-fix"],
            },
            {
                "row_number": 13,
                "column_name": "溶解浓度(uM)",
                "suggested_value": 10,
                "reason": "液体发货须填写溶解浓度",
                "confidence": 0.99,
                "action": "auto_fix",
                "source_rule_ids": ["mes-liquid-concentration"],
            },
        )

    monkeypatch.setattr("app.services.excel_review_service.call_chat_json", fake_call_chat_json)

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        structured_errors=[
            StructuredError(row_number=13, column_name="5'修饰", error_type="mes_validation", raw_message="该5'修饰不存在：5'FAM"),
            StructuredError(row_number=13, column_name="溶解浓度(uM)", error_type="mes_validation", raw_message="液体发货须填写溶解浓度"),
        ],
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    assert len(llm_calls) == 1
    assert any(
        item["row_number"] == 13
        and item["column_name"] == "5'修饰"
        and item["suggested_value"] == "5'6-FAM"
        and item["source"] == "llm"
        for item in audit["auto_apply_suggestions"]
    )
    assert any(
        item["row_number"] == 13
        and item["column_name"] == "溶解浓度(uM)"
        and item["suggested_value"] == 10
        and item["source"] == "llm"
        for item in audit["auto_apply_suggestions"]
    )


def test_run_excel_review_pipeline_targeted_stage_drops_llm_suggestions_outside_mes_error_cells(
    monkeypatch, tmp_path: Path
) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            12,
            {"干粉/液体": 12, "溶解浓度(uM)": 13, "备注": 18},
            {
                20: {"干粉/液体": None, "溶解浓度(uM)": None, "备注": "一管干粉一管液体"},
            },
            {"客户单位": "TEST"},
            "订单表格",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")
    monkeypatch.setattr(
        "app.services.excel_review_service.call_chat_json",
        lambda **kwargs: {
            "review_status": "manual_review",
            "summary": "LLM 试图根据备注推断发货状态",
            "suggestions": [
                {
                    "row_number": 20,
                    "column_name": "干粉/液体",
                    "suggested_value": "液体",
                    "reason": "根据备注推断应为液体",
                    "confidence": 0.90,
                    "action": "manual_review",
                    "source_rule_ids": ["remark-inference"],
                }
            ],
            "issues": [],
        },
    )

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        structured_errors=[
            StructuredError(
                row_number=20,
                column_name="溶解浓度(uM)",
                error_type="mes_validation",
                raw_message="液体发货须填写溶解浓度",
            )
        ],
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    audit = json.loads(Path(result["audit_log_file"]).read_text(encoding="utf-8"))
    assert result["status"] == "success"
    assert not any(item["column_name"] == "干粉/液体" for item in audit["all_suggestions"])
    assert not audit["manual_review_suggestions"]


def test_run_excel_review_pipeline_passes_rulebook_excerpt_and_mes_patch_constraints_to_llm(
    monkeypatch, tmp_path: Path
) -> None:
    excel_path = tmp_path / "input.xlsx"
    _create_valid_input_excel(excel_path)
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    captured: dict[str, object] = {}

    monkeypatch.setattr(
        "app.services.excel_review_service.read_excel_context",
        lambda path: (
            12,
            {"5'修饰": 1, "溶解浓度(uM)": 2, "干粉/液体": 3, "3'修饰": 4},
            {
                13: {"5'修饰": "5'FAM", "溶解浓度(uM)": None, "干粉/液体": "液体", "3'修饰": "??"},
            },
            {"客户单位": "TEST"},
            "订单表格",
        ),
    )
    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "test-key")

    def fake_call_chat_json(**kwargs):
        captured["user_content"] = kwargs["user_content"]
        captured["system_prompt"] = kwargs["system_prompt"]
        return {
            "review_status": "approved",
            "summary": "按规则输出 patch",
            "suggestions": [
                {
                    "row_number": 13,
                    "column_name": "5'修饰",
                    "suggested_value": "5'6-FAM",
                    "reason": "MES 明确报错且规则口径明确",
                    "confidence": 0.99,
                    "action": "auto_fix",
                    "source_rule_ids": ["mes-5fam-fix"],
                }
            ],
            "issues": [],
        }

    monkeypatch.setattr("app.services.excel_review_service.call_chat_json", fake_call_chat_json)

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        structured_errors=[
            StructuredError(
                row_number=13,
                column_name="5'修饰",
                error_type="mes_validation",
                raw_message="该5'修饰不存在：5'FAM",
            ),
            StructuredError(
                row_number=13,
                column_name="3'修饰",
                error_type="mes_validation",
                raw_message="修饰类型不正确",
            ),
        ],
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    payload = json.loads(str(captured["user_content"]))
    assert result["status"] == "success"
    assert payload["hard_constraints"]["must_emit_patch_for_mes_validation_when_rule_is_clear"] is True
    assert payload["hard_constraints"]["must_not_return_issue_only_for_clear_mes_validation"] is True
    assert payload["hard_constraints"]["must_cover_all_clear_mes_validation_fields_in_block"] is True
    assert "rulebook_excerpt" in payload
    assert set(payload["rulebook_excerpt"].keys()) == {"column_rules", "row_rules", "cross_row_rules"}
    assert "LLM + RAG 辅助修复" in str(captured["system_prompt"])


def test_run_excel_review_pipeline_rebuilds_invalid_existing_output_file(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    from openpyxl import Workbook

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    worksheet["A12"] = "引物ID"
    worksheet["B12"] = "引物名称*"
    worksheet["C12"] = "引物序列(5'to3')*"
    worksheet["A13"] = "P001"
    worksheet["B13"] = "HBV"
    worksheet["C13"] = "ATGC"
    workbook.save(excel_path)

    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    monkeypatch.setattr(
        "app.services.excel_review_service.extract_customer_unit_and_name",
        lambda path: ("TEST", "老师"),
    )
    monkeypatch.setattr("app.services.excel_review_service._api_key", lambda: "")

    target_dir = output_dir / "TEST"
    target_dir.mkdir(parents=True, exist_ok=True)
    broken_output = target_dir / "input_reviewed.xlsx"
    broken_output.write_bytes(excel_path.read_bytes()[:128])

    result = run_excel_review_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        auto_apply=False,
        settings=ExcelAutofixSettings(),
    )

    from app.adapters.excel.workbook import is_valid_excel_file

    assert result["status"] == "success"
    assert is_valid_excel_file(Path(result["output_file"])) is True
