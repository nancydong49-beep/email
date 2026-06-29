from __future__ import annotations

from app.adapters.rag.review_ingestion import build_rag_ingestion_records


def test_build_rag_ingestion_records_masks_sensitive_fields() -> None:
    records = build_rag_ingestion_records(
        sheet_name="Sheet1",
        row_context={
            15: {
                "引物名称": "P1",
                "引物序列": "ATCG",
                "客户姓名": "李老师",
                "客户Email": "li@example.com",
                "客户电话": "13800138000",
                "收货地址": "上海市浦东新区张江路100号",
            }
        },
        document_context={"客户单位": "广州国家实验室"},
        grouping_keys={15: "客户单位=广州国家实验室"},
        ingestion_policy={
            "embedding_columns": ["引物名称", "引物序列", "客户姓名", "客户Email"],
            "metadata_columns": ["客户单位", "客户姓名"],
            "excluded_columns": ["客户电话"],
            "sensitive_columns": {
                "客户姓名": "mask_name",
                "客户Email": "mask_email",
                "客户电话": "mask_phone",
                "收货地址": "mask_address",
            },
        },
    )

    assert len(records) == 1
    record = records[0]
    assert "李*师" in record["embedding_text"]
    assert "li***@example.com" in record["embedding_text"]
    assert "客户电话" not in record["embedding_text"]
    assert record["metadata"]["客户单位"] == "广州国家实验室"

