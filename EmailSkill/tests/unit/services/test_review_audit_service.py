from __future__ import annotations

import json
from pathlib import Path

from openpyxl import Workbook, load_workbook

from app.services.review_audit_service import apply_review_decision, load_review_audit, rollback_review_audit


def _create_review_workbook(path: Path) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "订单表格"
    worksheet["A12"] = "引物ID"
    worksheet["B12"] = "引物名称"
    worksheet["C12"] = "引物序列"
    worksheet["D12"] = "纯化方式"
    worksheet["A13"] = "P001"
    worksheet["B13"] = "TEST"
    worksheet["C13"] = "ATGC"
    worksheet["D13"] = "PAGE"
    workbook.save(path)


def test_apply_review_decision_updates_output_and_audit(tmp_path: Path) -> None:
    backup_file = tmp_path / "input_review_backup.xlsx"
    output_file = tmp_path / "input_reviewed.xlsx"
    audit_file = tmp_path / "input_review_audit.json"
    _create_review_workbook(backup_file)
    _create_review_workbook(output_file)
    audit_file.write_text(
        json.dumps(
            {
                "status": "manual_review",
                "backup_file": str(backup_file),
                "output_file": str(output_file),
                "all_suggestions": [
                    {
                        "suggestion_id": "sug-0001",
                        "row_number": 13,
                        "column_name": "纯化方式",
                        "current_value": "PAGE",
                        "suggested_value": "HPLC",
                        "reason": "修饰列非空时纯化方式必须为HPLC",
                        "confidence": 0.99,
                        "action": "manual_review",
                        "source_rule_ids": ["row-hplc"],
                    },
                    {
                        "suggestion_id": "sug-0002",
                        "row_number": 13,
                        "column_name": "引物名称",
                        "current_value": "TEST",
                        "suggested_value": "TEST-2",
                        "reason": "人工备选",
                        "confidence": 0.5,
                        "action": "manual_review",
                        "source_rule_ids": ["manual"],
                    },
                ],
                "manual_review_suggestions": [],
                "applied_changes": [],
                "rejected_changes": [],
                "effective_settings": {"allowed_fields": ["纯化方式", "引物名称"]},
                "program_global_review": {"approved_suggestion_ids": [], "blocked_suggestion_ids": [], "source": "disabled"},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    result = apply_review_decision(
        audit_log_file=audit_file,
        approved_suggestion_ids=["sug-0001"],
        blocked_suggestion_ids=["sug-0002"],
    )

    assert result["applied_change_count"] == 1
    assert result["remaining_manual_review_count"] == 0
    updated_payload = json.loads(audit_file.read_text(encoding="utf-8"))
    assert updated_payload["manual_decision"]["approved_suggestion_ids"] == ["sug-0001"]
    assert updated_payload["blocked_review_suggestions"][0]["suggestion_id"] == "sug-0002"

    workbook = load_workbook(output_file)
    worksheet = workbook["订单表格"]
    assert worksheet["D13"].value == "HPLC"
    workbook.close()


def test_apply_review_decision_rejects_unknown_suggestion_id(tmp_path: Path) -> None:
    backup_file = tmp_path / "input_review_backup.xlsx"
    output_file = tmp_path / "input_reviewed.xlsx"
    audit_file = tmp_path / "input_review_audit.json"
    _create_review_workbook(backup_file)
    _create_review_workbook(output_file)
    audit_file.write_text(
        json.dumps(
            {
                "backup_file": str(backup_file),
                "output_file": str(output_file),
                "all_suggestions": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    try:
        apply_review_decision(
            audit_log_file=audit_file,
            approved_suggestion_ids=["missing-id"],
        )
    except ValueError as exc:
        assert "未知 suggestion_id" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_load_review_audit_rejects_invalid_json(tmp_path: Path) -> None:
    audit_file = tmp_path / "input_review_audit.json"
    audit_file.write_text("{broken", encoding="utf-8")

    try:
        load_review_audit(audit_file)
    except ValueError as exc:
        assert "audit_log_file 解析失败" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_rollback_review_audit_restores_backup_and_resets_audit(tmp_path: Path) -> None:
    backup_file = tmp_path / "input_review_backup.xlsx"
    output_file = tmp_path / "input_reviewed.xlsx"
    audit_file = tmp_path / "input_review_audit.json"
    _create_review_workbook(backup_file)
    _create_review_workbook(output_file)
    workbook = load_workbook(output_file)
    worksheet = workbook["订单表格"]
    worksheet["D13"] = "HPLC"
    workbook.save(output_file)
    workbook.close()
    audit_file.write_text(
        json.dumps(
            {
                "status": "success",
                "backup_file": str(backup_file),
                "output_file": str(output_file),
                "all_suggestions": [
                    {
                        "suggestion_id": "sug-0001",
                        "row_number": 13,
                        "column_name": "纯化方式",
                        "current_value": "PAGE",
                        "suggested_value": "HPLC",
                        "reason": "修饰列非空时纯化方式必须为HPLC",
                        "confidence": 0.99,
                        "action": "manual_review",
                        "source_rule_ids": ["row-hplc"],
                    }
                ],
                "manual_review_suggestions": [],
                "blocked_review_suggestions": [{"suggestion_id": "sug-x"}],
                "applied_changes": [{"column_name": "纯化方式"}],
                "rejected_changes": [],
                "program_global_review": {"approved_suggestion_ids": ["sug-0001"], "blocked_suggestion_ids": ["sug-x"]},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    result = rollback_review_audit(audit_log_file=audit_file)

    assert result["rolled_back"] is True
    assert result["remaining_manual_review_count"] == 1
    updated_payload = json.loads(audit_file.read_text(encoding="utf-8"))
    assert updated_payload["applied_changes"] == []
    assert updated_payload["blocked_review_suggestions"] == []
    assert updated_payload["manual_decision"]["rollback"] is True
    workbook = load_workbook(output_file)
    worksheet = workbook["订单表格"]
    assert worksheet["D13"].value == "PAGE"
    workbook.close()


def test_apply_review_decision_rejects_payload_paths_outside_allowed_root(tmp_path: Path) -> None:
    allowed_root = tmp_path / "output"
    allowed_root.mkdir()
    backup_file = tmp_path / "outside_backup.xlsx"
    output_file = allowed_root / "input_reviewed.xlsx"
    audit_file = allowed_root / "input_review_audit.json"
    _create_review_workbook(backup_file)
    _create_review_workbook(output_file)
    audit_file.write_text(
        json.dumps(
            {
                "backup_file": str(backup_file),
                "output_file": str(output_file),
                "all_suggestions": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    try:
        apply_review_decision(audit_log_file=audit_file, allowed_root=allowed_root)
    except ValueError as exc:
        assert "backup_file 超出允许目录" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_rollback_review_audit_rejects_payload_paths_outside_allowed_root(tmp_path: Path) -> None:
    allowed_root = tmp_path / "output"
    allowed_root.mkdir()
    backup_file = allowed_root / "input_review_backup.xlsx"
    output_file = tmp_path / "outside_reviewed.xlsx"
    audit_file = allowed_root / "input_review_audit.json"
    _create_review_workbook(backup_file)
    audit_file.write_text(
        json.dumps(
            {
                "backup_file": str(backup_file),
                "output_file": str(output_file),
                "all_suggestions": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    try:
        rollback_review_audit(audit_log_file=audit_file, allowed_root=allowed_root)
    except ValueError as exc:
        assert "output_file 超出允许目录" in str(exc)
    else:
        raise AssertionError("expected ValueError")
