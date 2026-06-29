from __future__ import annotations

from pathlib import Path

from app.adapters.rag.review_rule_loader import load_review_rulebook


def test_load_review_rulebook_uses_default_markdown_only_when_yaml_not_provided() -> None:
    rulebook = load_review_rulebook()

    assert rulebook["rule_source"] == "default"
    assert rulebook["rule_source_path"] is None
    assert rulebook["column_rules"] == []
    assert rulebook["row_rules"] == []
    assert rulebook["cross_row_rules"] == []
    assert rulebook["markdown_rule_source_path"].endswith("mes_import_rules.md")


def test_load_review_rulebook_uses_yaml_config_only(tmp_path: Path) -> None:
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()

    yaml_path = rag_dir / "excel_review_rules.template.yaml"
    yaml_path.write_text(
        """
version: 1
pipeline:
  markdown_rule_source: mes_import_rules.md
  grouping:
    key_columns: ["客户单位"]
column_rules:
  - id: yaml-rule
    column: 纯化方式
row_rules: []
cross_row_rules: []
global_rules: []
        """.strip(),
        encoding="utf-8",
    )
    (rag_dir / "mes_import_rules.md").write_text(
        """
# 规则

## Execution Rules (Machine Readable)
```json
{
  "execution_rules": {
    "column_rules": [
      {"id": "md-rule", "column": "5'修饰"}
    ],
    "row_rules": [
      {"id": "row-rule", "assert": {"column": "纯化方式"}}
    ],
    "cross_row_rules": [],
    "global_rules": []
  }
}
```
        """.strip(),
        encoding="utf-8",
    )

    rulebook = load_review_rulebook(yaml_path)

    assert rulebook["rule_source"] == "yaml"
    assert rulebook["column_rules"] == [{"id": "yaml-rule", "column": "纯化方式"}]
    assert rulebook["row_rules"] == []
    assert rulebook["markdown_rule_source_path"].endswith("mes_import_rules.md")
