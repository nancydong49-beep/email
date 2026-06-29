from __future__ import annotations

from app.core.settings import ExcelAutofixSettings
from app.services.excel_autofix_service import run_excel_autofix_pipeline


def test_run_excel_autofix_pipeline_delegates_to_excel_review_pipeline(monkeypatch, tmp_path) -> None:
    excel_path = tmp_path / "input.xlsx"
    excel_path.write_text("placeholder", encoding="utf-8")
    output_dir = tmp_path / "output"
    rag_dir = tmp_path / "rag"
    rulebook_path = tmp_path / "rules.yaml"
    rulebook_path.write_text("version: 1\n", encoding="utf-8")

    captured: dict[str, object] = {}

    def fake_run_excel_review_pipeline(**kwargs):
        captured.update(kwargs)
        return {"status": "success", "output_file": str(output_dir / "reviewed.xlsx")}

    monkeypatch.setattr(
        "app.services.excel_autofix_service.run_excel_review_pipeline",
        fake_run_excel_review_pipeline,
    )

    result = run_excel_autofix_pipeline(
        excel_path=excel_path,
        output_dir=output_dir,
        rag_corpus_dir=rag_dir,
        review_rulebook_path=rulebook_path,
        auto_apply=False,
        allowed_fields=["纯化方式"],
        max_retries=3,
        min_llm_confidence=0.8,
        rag_top_k=8,
        settings=ExcelAutofixSettings(default_allowed_fields=[]),
    )

    assert result["status"] == "success"
    assert captured["excel_path"] == excel_path
    assert captured["output_dir"] == output_dir
    assert captured["rag_corpus_dir"] == rag_dir
    assert captured["review_rulebook_path"] == rulebook_path
    assert captured["auto_apply"] is False

