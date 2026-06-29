from __future__ import annotations

from pathlib import Path

from app.adapters.rag.local_retriever import build_rag_queries, build_retrieval_index, load_local_rag_knowledge, retrieve_local_rag, tokenize
from app.domain.models.autofix import StructuredError


def test_tokenize_keeps_cjk_and_ascii() -> None:
    tokens = tokenize("第15行 3'bhq1 -> 3'BHQ1 HPLC")
    assert "第15行" in tokens
    assert "3'bhq1" in tokens
    assert "hplc" in tokens


def test_retrieve_local_rag_prefers_row_related_chunks(tmp_path: Path) -> None:
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text(
        "# 规则\n1. 当 3'修饰 存在小写时，需要转为大写。\n2. 纯化方式需要为 HPLC。\n",
        encoding="utf-8",
    )
    (rag_dir / "historical_error_fixes.jsonl").write_text(
        '{"column_name":"3\'修饰","new_value":"3\'BHQ1","reason":"修饰转大写"}\n',
        encoding="utf-8",
    )
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    chunks, _, _ = load_local_rag_knowledge(rag_dir)
    results = retrieve_local_rag(
        chunks=chunks,
        headers={"3'修饰": 1, "纯化方式": 2},
        row_context={15: {"3'修饰": "3'bhq1", "纯化方式": "ii"}},
        document_context={},
        structured_errors=[],
        top_k=3,
    )

    assert results
    assert any("3'修饰" in item["text"] for item in results)
    assert all("score" in item for item in results)


def test_load_local_rag_knowledge_splits_rules_by_entries(tmp_path: Path) -> None:
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text(
        "# 修饰规则\n1. 当 3'修饰 存在小写时，需要转为大写。\n2. 当 5'修饰 存在小写时，需要转为大写。\n# 纯化规则\n1. 修饰不为空时，纯化方式必须为 HPLC。\n",
        encoding="utf-8",
    )
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    chunks, _, _ = load_local_rag_knowledge(rag_dir)
    rule_chunks = [item for item in chunks if item["source_type"] == "rules"]

    assert len(rule_chunks) == 3
    assert any(item["metadata"]["field_scope"] == ["3'修饰"] for item in rule_chunks)
    assert any(item["metadata"]["field_scope"] == ["5'修饰"] for item in rule_chunks)
    assert any("purification" in item["metadata"]["error_types"] for item in rule_chunks)


def test_build_rag_queries_adds_error_type_and_customer_queries() -> None:
    queries = build_rag_queries(
        headers={"3'修饰": 1},
        row_context={15: {"客户单位": "TEST", "3'修饰": "3'bhq1"}},
        document_context={},
        structured_errors=[StructuredError(row_number=15, column_name="3'修饰", error_type="modifier_case", raw_message="包含小写字母")],
        customer_preferences={"customers": [{"customer_key": "default"}, {"customer_key": "TEST"}]},
    )

    query_types = {item["query_type"] for item in queries}
    assert "row" in query_types
    assert "column_issue" in query_types
    assert "error_type" in query_types
    assert "customer" in query_types


def test_retrieve_local_rag_keeps_source_diversity(tmp_path: Path) -> None:
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text(
        "# 规则\n1. 当 3'修饰 存在小写时，需要转为大写。\n2. 修饰存在时纯化方式必须为 HPLC。\n",
        encoding="utf-8",
    )
    (rag_dir / "historical_error_fixes.jsonl").write_text(
        '\n'.join(
            [
                '{"column_name":"3\'修饰","old_value":"3\'bhq1","new_value":"3\'BHQ1","reason":"修饰转大写","customer_key":"TEST"}',
                '{"column_name":"纯化方式","old_value":"ii","new_value":"HPLC","reason":"修饰存在时纯化方式必须为HPLC","customer_key":"TEST"}',
            ]
        ),
        encoding="utf-8",
    )
    (rag_dir / "customer_preferences.json").write_text(
        '{"customers":[{"customer_key":"TEST","preferences":{"preferred_purification_when_modified":"HPLC"}}]}',
        encoding="utf-8",
    )

    chunks, _, preferences = load_local_rag_knowledge(rag_dir)
    results = retrieve_local_rag(
        chunks=chunks,
        headers={"3'修饰": 1, "纯化方式": 2},
        row_context={15: {"客户单位": "TEST", "3'修饰": "3'bhq1", "纯化方式": "ii"}},
        document_context={},
        structured_errors=[StructuredError(row_number=15, column_name="3'修饰", error_type="modifier_case", raw_message="包含小写字母")],
        top_k=4,
        customer_preferences=preferences,
    )

    source_types = {item["source_type"] for item in results}
    assert "rules" in source_types
    assert "history" in source_types
    assert "preferences" in source_types


def test_build_rag_queries_uses_document_context_for_customer_queries() -> None:
    queries = build_rag_queries(
        headers={"3'修饰": 1},
        row_context={15: {"3'修饰": "3'bhq1"}},
        document_context={"客户姓名": "TEST", "客户单位": "东华大学"},
        structured_errors=[],
        customer_preferences={"customers": [{"customer_key": "default"}, {"customer_key": "TEST"}]},
    )

    query_types = {item["query_type"] for item in queries}
    assert "document_field" in query_types
    customer_queries = [item for item in queries if item["query_type"] == "customer"]
    assert any(item["customer_key"] == "TEST" for item in customer_queries)


def test_build_rag_queries_is_row_oriented() -> None:
    queries = build_rag_queries(
        headers={"3'修饰": 1, "纯化方式": 2},
        row_context={15: {"3'修饰": "3'bhq1", "纯化方式": "ii"}},
        document_context={"客户单位": "TEST"},
        structured_errors=[],
        customer_preferences={"customers": [{"customer_key": "default"}, {"customer_key": "TEST"}]},
    )

    query_types = {item["query_type"] for item in queries}

    assert "row" in query_types
    assert "document_field" in query_types
    assert "column" not in query_types
    assert "row_linkage" not in query_types


def test_build_rag_queries_adds_row_query_for_multi_column_validation() -> None:
    queries = build_rag_queries(
        headers={"5'修饰": 1, "3'修饰": 2, "纯化方式": 3},
        row_context={15: {"5'修饰": "5'FAM", "3'修饰": "3'BHQ1", "纯化方式": "PAGE"}},
        document_context={},
        structured_errors=[],
        customer_preferences={"customers": []},
    )

    row_queries = [item for item in queries if item["query_type"] == "row"]

    assert row_queries
    assert row_queries[0]["column_names"] == ["3'修饰", "5'修饰", "纯化方式"]


def test_build_rag_queries_row_query_uses_full_row_values() -> None:
    queries = build_rag_queries(
        headers={"5'修饰": 1, "纯化方式": 2},
        row_context={
            15: {"5'修饰": "5'FAM", "纯化方式": "HPLC"},
            16: {"5'修饰": "5'CY5", "纯化方式": "PAGE"},
        },
        document_context={},
        structured_errors=[],
        customer_preferences={"customers": []},
    )

    row_query = next(item for item in queries if item["query_type"] == "row")

    assert '"row_number": 15' in row_query["text"]
    assert '"5\'修饰": "5\'FAM"' in row_query["text"]
    assert '"纯化方式": "HPLC"' in row_query["text"]


def test_build_rag_queries_serializes_non_json_excel_values() -> None:
    class FakeArrayFormula:
        def __str__(self) -> str:
            return "=SUM(A1:A2)"

    queries = build_rag_queries(
        headers={"引物序列": 1},
        row_context={15: {"引物序列": FakeArrayFormula()}},
        document_context={},
        structured_errors=[],
        customer_preferences={"customers": []},
    )

    row_query = next(item for item in queries if item["query_type"] == "row")
    assert '=SUM(A1:A2)' in row_query["text"]


def test_retrieve_local_rag_returns_match_summary(tmp_path: Path) -> None:
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("# 规则\n1. 当 3'修饰 存在小写时，需要转为大写。\n", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[{"customer_key":"TEST","preferences":{"preferred_purification_when_modified":"HPLC"}}]}', encoding="utf-8")

    chunks, _, preferences = load_local_rag_knowledge(rag_dir)
    results = retrieve_local_rag(
        chunks=chunks,
        headers={"3'修饰": 1},
        row_context={15: {"3'修饰": "3'bhq1"}},
        document_context={"客户姓名": "TEST"},
        structured_errors=[StructuredError(row_number=15, column_name="3'修饰", error_type="modifier_case", raw_message="包含小写字母")],
        top_k=2,
        customer_preferences=preferences,
    )

    assert results
    assert all("match_summary" in item for item in results)
    assert all("retrieval_stats" in item for item in results)


def test_retrieve_local_rag_supports_retrieval_index(tmp_path: Path) -> None:
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text("# 规则\n1. 当 3'修饰 存在小写时，需要转为大写。\n", encoding="utf-8")
    (rag_dir / "historical_error_fixes.jsonl").write_text('{"column_name":"3\'修饰","new_value":"3\'BHQ1","reason":"修饰转大写"}\n', encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    chunks, _, preferences = load_local_rag_knowledge(rag_dir)
    retrieval_index = build_retrieval_index(chunks)
    results = retrieve_local_rag(
        chunks=chunks,
        headers={"3'修饰": 1},
        row_context={15: {"3'修饰": "3'bhq1"}},
        document_context={},
        structured_errors=[StructuredError(row_number=15, column_name="3'修饰", error_type="modifier_case", raw_message="包含小写字母")],
        top_k=2,
        customer_preferences=preferences,
        retrieval_index=retrieval_index,
    )

    assert results
    assert results[0]["retrieval_stats"]["candidate_chunks"] <= results[0]["retrieval_stats"]["total_chunks"]


def test_retrieve_local_rag_prioritizes_exact_mes_error_mapping_rule(tmp_path: Path) -> None:
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text(
        (
            "# 5'修饰\n"
            "1. 若 MES 明确报错 `该5'修饰不存在：5'FAM`，必须输出 patch：`5'FAM` -> `5'6-FAM`。\n"
            "# 纯化方式\n"
            "1. 当 5'修饰 或 3'修饰 任一非空时，纯化方式必须为 HPLC。\n"
        ),
        encoding="utf-8",
    )
    (rag_dir / "historical_error_fixes.jsonl").write_text(
        '{"column_name":"纯化方式","new_value":"HPLC","reason":"修饰存在时纯化方式必须为HPLC"}\n',
        encoding="utf-8",
    )
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    chunks, _, preferences = load_local_rag_knowledge(rag_dir)
    retrieval_index = build_retrieval_index(chunks)
    results = retrieve_local_rag(
        chunks=chunks,
        headers={"5'修饰": 1, "纯化方式": 2},
        row_context={13: {"5'修饰": "5'FAM", "纯化方式": "HPLC"}},
        document_context={},
        structured_errors=[
            StructuredError(
                row_number=13,
                column_name="5'修饰",
                error_type="mes_validation",
                raw_message="该5'修饰不存在：5'FAM",
            )
        ],
        top_k=3,
        customer_preferences=preferences,
        retrieval_index=retrieval_index,
    )

    assert results
    assert "5'6-FAM" in results[0]["text"]


def test_retrieve_local_rag_keeps_exact_mapping_when_block_has_repeated_other_errors(tmp_path: Path) -> None:
    rag_dir = tmp_path / "rag"
    rag_dir.mkdir()
    (rag_dir / "mes_import_rules.md").write_text(
        (
            "# 5'修饰\n"
            "1. 若 MES 明确报错 `该5'修饰不存在：5'FAM`，必须输出 patch：`5'修饰=5'6-FAM`。\n"
            "# 溶解浓度(uM)\n"
            "1. 若 MES 明确报错 `液体发货须填写溶解浓度`，且该行 `干粉/液体=液体`、当前浓度为空，必须输出 patch：`溶解浓度(uM)=10`。\n"
            "2. `干粉/液体` 必须与 `溶解浓度(uM)` 联动判断。\n"
            "3. 同一行 `干粉/液体=液体` 且 `溶解浓度(uM)` 为空时，`溶解浓度(uM)=10`。\n"
        ),
        encoding="utf-8",
    )
    (rag_dir / "historical_error_fixes.jsonl").write_text("", encoding="utf-8")
    (rag_dir / "customer_preferences.json").write_text('{"customers":[]}', encoding="utf-8")

    chunks, _, preferences = load_local_rag_knowledge(rag_dir)
    retrieval_index = build_retrieval_index(chunks)
    results = retrieve_local_rag(
        chunks=chunks,
        headers={"5'修饰": 1, "干粉/液体": 2, "溶解浓度(uM)": 3},
        row_context={
            13: {"5'修饰": "5'FAM", "干粉/液体": "液体", "溶解浓度(uM)": ""},
            14: {"干粉/液体": "液体", "溶解浓度(uM)": ""},
            15: {"干粉/液体": "液体", "溶解浓度(uM)": ""},
        },
        document_context={},
        structured_errors=[
            StructuredError(row_number=13, column_name="溶解浓度(uM)", error_type="mes_validation", raw_message="液体发货须填写溶解浓度"),
            StructuredError(row_number=14, column_name="溶解浓度(uM)", error_type="mes_validation", raw_message="液体发货须填写溶解浓度"),
            StructuredError(row_number=15, column_name="溶解浓度(uM)", error_type="mes_validation", raw_message="液体发货须填写溶解浓度"),
            StructuredError(row_number=13, column_name="5'修饰", error_type="mes_validation", raw_message="该5'修饰不存在：5'FAM"),
        ],
        top_k=3,
        customer_preferences=preferences,
        retrieval_index=retrieval_index,
    )

    assert results
    assert any("5'6-FAM" in item["text"] for item in results)
    assert any("溶解浓度(uM)=10" in item["text"] for item in results)
