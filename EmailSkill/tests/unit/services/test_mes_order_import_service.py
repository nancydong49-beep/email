from __future__ import annotations

from pathlib import Path

from app.adapters.mes.api_client import MesApiValidationError
from app.domain.models.autofix import StructuredError
from app.services.mes_order_import_service import MesImportOptions, MesOrderImportService


def test_mes_order_import_service_retries_with_mes_validation_errors(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    excel_path.write_text("placeholder", encoding="utf-8")
    llm_fixed = tmp_path / "llm_fixed.xlsx"
    llm_fixed.write_text("llm", encoding="utf-8")

    autofix_calls: list[dict[str, object]] = []

    def fake_run_mes_excel_autofix(*, excel_path, structured_errors=None):
        autofix_calls.append(
            {
                "excel_path": excel_path,
                "structured_errors": structured_errors,
            }
        )
        return llm_fixed

    run_once_calls: list[Path] = []

    def fake_run_once(self, *, options, excel_path, export_dir, used_autofix):
        run_once_calls.append(excel_path)
        if excel_path == options.excel_path:
            raise MesApiValidationError(
                "200 OK: 校验失败",
                [{"fullCellRef": "'订单表格'!E13", "message": "5'修饰类型不正确"}],
            )
        return {
            "ok": True,
            "excel": str(excel_path),
            "production_order_number": "Q1",
            "production_order_id": 101,
            "quote_sheet_generated": False,
            "quote_exported": False,
            "quote_export_path": None,
            "quote_cleaned": False,
            "quote_cleaned_path": None,
            "quote_original_copy_path": None,
            "quote_total_amount": None,
            "quote_order_number": None,
            "used_autofix": used_autofix,
        }

    monkeypatch.setattr("app.services.mes_order_import_service.run_mes_excel_autofix", fake_run_mes_excel_autofix)
    monkeypatch.setattr(
        "app.services.mes_order_import_service.read_excel_context",
        lambda path: (12, {"5'修饰": 5}, {}, {}, "订单表格"),
    )
    monkeypatch.setattr(MesOrderImportService, "_run_once", fake_run_once)

    options = MesImportOptions(
        excel_path=excel_path,
        web_url="http://example.com/login",
        web_user="MW",
        web_password="12345678",
        retry_with_autofix=True,
    )

    result = MesOrderImportService().run(options)

    assert result["ok"] is False
    assert result["status"] == "customer_review_required"
    assert result["customer_review_required"] is True
    assert result["retry_excel"] == str(llm_fixed)
    assert result["reviewed_attachment_path"] == str(llm_fixed)
    assert run_once_calls == [excel_path]
    assert len(autofix_calls) == 1
    assert autofix_calls[0]["structured_errors"] == [
        StructuredError(
            row_number=13,
            column_name="5'修饰",
            error_type="mes_validation",
            raw_message="5'修饰类型不正确",
        )
    ]


def test_mes_order_import_service_includes_review_summary_lines_when_audit_exists(monkeypatch, tmp_path: Path) -> None:
    excel_path = tmp_path / "input.xlsx"
    excel_path.write_text("placeholder", encoding="utf-8")
    llm_fixed = tmp_path / "llm_fixed.xlsx"
    llm_fixed.write_text("llm", encoding="utf-8")
    (tmp_path / "llm_fixed_review_audit.json").write_text(
        '{"applied_changes":[{"row_number":13,"column_name":"5\'修饰","old_value":"5\'FAM","new_value":"5\'6-FAM"}]}',
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "app.services.mes_order_import_service.run_mes_excel_autofix",
        lambda **kwargs: llm_fixed,
    )
    monkeypatch.setattr(
        "app.services.mes_order_import_service.read_excel_context",
        lambda path: (12, {"5'修饰": 5}, {}, {}, "订单表格"),
    )

    def fake_run_once(self, *, options, excel_path, export_dir, used_autofix):
        raise MesApiValidationError(
            "200 OK: 校验失败",
            [{"fullCellRef": "'订单表格'!E13", "message": "5'修饰类型不正确"}],
        )

    monkeypatch.setattr(MesOrderImportService, "_run_once", fake_run_once)

    result = MesOrderImportService().run(
        MesImportOptions(
            excel_path=excel_path,
            web_url="http://example.com/login",
            web_user="MW",
            web_password="12345678",
            retry_with_autofix=True,
        )
    )

    assert result["customer_review_required"] is True
    assert result["review_summary_lines"] == ["第13行 5'修饰：5'FAM -> 5'6-FAM"]
