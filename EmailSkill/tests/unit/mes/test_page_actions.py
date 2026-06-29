from __future__ import annotations

from pathlib import Path

from app.domain.models.autofix import StructuredError
from app.adapters.mes.page_actions import run_mes_excel_autofix


def test_run_mes_excel_autofix_reads_json_stdout(monkeypatch, tmp_path: Path) -> None:
    fixed = tmp_path / "fixed.xlsx"
    fixed.write_text("ok", encoding="utf-8")

    class FakeCompleted:
        returncode = 0
        stdout = f'{{"status":"success","output_file":"{fixed}"}}'
        stderr = ""

    def fake_run(command, capture_output, text, check, env):
        assert env is not None
        assert str(command[1]).endswith("scripts/mes_excel_autofix_skill.py")
        return FakeCompleted()

    monkeypatch.setattr("app.adapters.mes.page_actions.subprocess.run", fake_run)

    result = run_mes_excel_autofix(tmp_path / "input.xlsx", tmp_path)

    assert result == fixed


def test_run_mes_excel_autofix_passes_structured_errors(monkeypatch, tmp_path: Path) -> None:
    fixed = tmp_path / "fixed.xlsx"
    fixed.write_text("ok", encoding="utf-8")
    captured: dict[str, object] = {}

    class FakeCompleted:
        returncode = 0
        stdout = f'{{"status":"success","output_file":"{fixed}"}}'
        stderr = ""

    def fake_run(command, capture_output, text, check, env):
        captured["command"] = command
        captured["env"] = env
        return FakeCompleted()

    monkeypatch.setattr("app.adapters.mes.page_actions.subprocess.run", fake_run)
    monkeypatch.setenv("MES_FIX_LLM_API_KEY", "mes-fix-key")

    result = run_mes_excel_autofix(
        tmp_path / "input.xlsx",
        tmp_path,
        structured_errors=[
            StructuredError(row_number=13, column_name="5'修饰", error_type="mes_validation", raw_message="修饰类型不正确")
        ],
    )

    assert result == fixed
    command = list(captured["command"])
    assert str(command[1]).endswith("scripts/mes_excel_autofix_skill.py")
    assert "--structured-errors-json" in command
    assert captured["env"]["MES_FIX_LLM_API_KEY"] == "mes-fix-key"


def test_run_mes_excel_autofix_clears_disabled_flag(monkeypatch, tmp_path: Path) -> None:
    fixed = tmp_path / "fixed.xlsx"
    fixed.write_text("ok", encoding="utf-8")
    captured: dict[str, object] = {}

    class FakeCompleted:
        returncode = 0
        stdout = f'{{"status":"success","output_file":"{fixed}"}}'
        stderr = ""

    def fake_run(command, capture_output, text, check, env):
        captured["env"] = env
        return FakeCompleted()

    monkeypatch.setattr("app.adapters.mes.page_actions.subprocess.run", fake_run)
    monkeypatch.setenv("MES_FIX_LLM_API_KEY", "mes-fix-key")

    monkeypatch.setenv("MES_FIX_LLM_DISABLED", "1")
    result = run_mes_excel_autofix(tmp_path / "input.xlsx", tmp_path)

    assert result == fixed
    assert captured["env"]["MES_FIX_LLM_API_KEY"] == "mes-fix-key"
    assert "MES_FIX_LLM_DISABLED" not in captured["env"]
