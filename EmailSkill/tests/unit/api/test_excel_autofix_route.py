from __future__ import annotations

import json
from pathlib import Path

import pytest


pytest.importorskip("fastapi")
from fastapi import HTTPException

from app.api.routes.excel_autofix import (
    autofix_excel,
    get_review_audit_detail,
    list_review_audits,
    post_review_decision,
    post_review_rollback,
    review_console_ui,
)
from app.schemas.excel_autofix import ExcelAutofixRequest
from app.schemas.excel_review import ReviewDecisionRequest, ReviewRollbackRequest


def _allow_tmp_api_paths(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("app.api.path_guard.allowed_api_roots", lambda: (tmp_path.resolve(),))


def test_excel_autofix_route_invokes_default_review_pipeline(monkeypatch, tmp_path: Path) -> None:
    def fake_run_excel_autofix_pipeline(**kwargs):
        return {
            "status": "success",
            "review_rulebook_path": str(kwargs.get("review_rulebook_path") or ""),
            "auto_apply": kwargs.get("auto_apply"),
            "allowed_fields": kwargs.get("allowed_fields"),
            "max_retries": kwargs.get("max_retries"),
            "min_llm_confidence": kwargs.get("min_llm_confidence"),
            "rag_top_k": kwargs.get("rag_top_k"),
        }

    monkeypatch.setattr(
        "app.api.routes.excel_autofix.run_excel_autofix_pipeline",
        fake_run_excel_autofix_pipeline,
    )
    _allow_tmp_api_paths(monkeypatch, tmp_path)

    result = autofix_excel(
        ExcelAutofixRequest(
            excel_path=str(tmp_path / "input.xlsx"),
            output_dir=str(tmp_path / "output"),
            rag_corpus_dir=str(tmp_path / "rag"),
            review_rulebook_path=str(tmp_path / "review_rules.yaml"),
            auto_apply=False,
            allowed_fields=["5'修饰"],
            max_retries=3,
            min_llm_confidence=0.91,
            rag_top_k=4,
        )
    )

    assert result["status"] == "success"
    assert result["review_rulebook_path"] == str(tmp_path / "review_rules.yaml")
    assert result["auto_apply"] is False
    assert result["allowed_fields"] == ["5'修饰"]
    assert result["max_retries"] == 3
    assert result["min_llm_confidence"] == 0.91
    assert result["rag_top_k"] == 4


def test_excel_review_list_route_returns_recent_audits(monkeypatch, tmp_path: Path) -> None:
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    output_root = tmp_path / "output"
    customer_dir = output_root / "TEST"
    customer_dir.mkdir(parents=True)
    audit_file = customer_dir / "sample_review_audit.json"
    audit_file.write_text(
        json.dumps(
            {
                "status": "manual_review",
                "source_file": "/tmp/source.xlsx",
                "output_file": "/tmp/output.xlsx",
                "manual_review_suggestions": [{"id": 1}],
                "applied_changes": [{"id": 1}, {"id": 2}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    result = list_review_audits(output_dir=str(output_root), limit=20)

    assert result["count"] == 1
    assert result["items"][0]["status"] == "manual_review"
    assert result["items"][0]["applied_change_count"] == 2


def test_excel_review_detail_route_returns_payload(monkeypatch, tmp_path: Path) -> None:
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    output_root = tmp_path / "output"
    customer_dir = output_root / "TEST"
    customer_dir.mkdir(parents=True)
    audit_file = customer_dir / "sample_review_audit.json"
    payload = {"status": "success", "applied_changes": [{"row_number": 13}]}
    audit_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    result = get_review_audit_detail(output_dir=str(output_root), audit_log_file=str(audit_file))

    assert result["payload"]["status"] == "success"
    assert result["payload"]["applied_changes"][0]["row_number"] == 13


def test_excel_review_detail_route_rejects_outside_output_dir(monkeypatch, tmp_path: Path) -> None:
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    output_root = tmp_path / "output"
    output_root.mkdir()
    outside_file = tmp_path / "outside_review_audit.json"
    outside_file.write_text("{}", encoding="utf-8")

    with pytest.raises(HTTPException) as exc_info:
        get_review_audit_detail(output_dir=str(output_root), audit_log_file=str(outside_file))

    assert exc_info.value.status_code == 400


def test_excel_review_detail_route_returns_parse_error_for_invalid_json(monkeypatch, tmp_path: Path) -> None:
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    output_root = tmp_path / "output"
    output_root.mkdir()
    audit_file = output_root / "broken_review_audit.json"
    audit_file.write_text("{broken", encoding="utf-8")

    with pytest.raises(HTTPException) as exc_info:
        get_review_audit_detail(output_dir=str(output_root), audit_log_file=str(audit_file))

    assert exc_info.value.status_code == 500
    assert "audit_log_file 解析失败" in exc_info.value.detail


def test_excel_review_decision_route_invokes_service(monkeypatch, tmp_path: Path) -> None:
    def fake_apply_review_decision(**kwargs):
        return {
            "status": "manual_review",
            "audit_log_file": kwargs["audit_log_file"].as_posix(),
            "approved_suggestion_ids": kwargs["approved_suggestion_ids"],
            "blocked_suggestion_ids": kwargs["blocked_suggestion_ids"],
        }

    monkeypatch.setattr("app.api.routes.excel_autofix.apply_review_decision", fake_apply_review_decision)
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    output_dir = tmp_path / "output"
    audit_file = output_dir / "TEST" / "sample_review_audit.json"
    audit_file.parent.mkdir(parents=True)
    audit_file.write_text("{}", encoding="utf-8")

    result = post_review_decision(
        ReviewDecisionRequest(
            audit_log_file=str(audit_file),
            approved_suggestion_ids=["sug-0001"],
            blocked_suggestion_ids=["sug-0002"],
        ),
        output_dir=str(output_dir),
    )

    assert result["approved_suggestion_ids"] == ["sug-0001"]


def test_excel_review_ui_route_returns_html(monkeypatch, tmp_path: Path) -> None:
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    response = review_console_ui(output_dir=str(tmp_path / "output"))
    body = response.body.decode("utf-8")

    assert response.status_code == 200
    assert "Review Console" in body
    assert "/excel/reviews/detail" in body
    assert "/excel/reviews/rollback" in body
    assert "__OUTPUT_DIR_JSON__" not in body
    assert str((tmp_path / "output").resolve()) in body


def test_excel_review_rollback_route_invokes_service(monkeypatch, tmp_path: Path) -> None:
    def fake_rollback_review_audit(**kwargs):
        return {
            "status": "manual_review",
            "audit_log_file": kwargs["audit_log_file"].as_posix(),
            "rolled_back": True,
            "remaining_manual_review_count": 2,
        }

    monkeypatch.setattr("app.api.routes.excel_autofix.rollback_review_audit", fake_rollback_review_audit)
    _allow_tmp_api_paths(monkeypatch, tmp_path)
    output_dir = tmp_path / "output"
    audit_file = output_dir / "TEST" / "sample_review_audit.json"
    audit_file.parent.mkdir(parents=True)
    audit_file.write_text("{}", encoding="utf-8")

    result = post_review_rollback(ReviewRollbackRequest(audit_log_file=str(audit_file)), output_dir=str(output_dir))

    assert result["rolled_back"] is True


def test_excel_autofix_route_rejects_outside_allowed_root(monkeypatch, tmp_path: Path) -> None:
    _allow_tmp_api_paths(monkeypatch, tmp_path)

    with pytest.raises(HTTPException) as exc_info:
        autofix_excel(
            ExcelAutofixRequest(
                excel_path=str(tmp_path.parent / "outside.xlsx"),
                output_dir=str(tmp_path / "output"),
            )
        )

    assert exc_info.value.status_code == 400
    assert "必须位于 data/ 目录内" in exc_info.value.detail
