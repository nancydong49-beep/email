# Excel 修复策略

## 目标
- Excel 自动修复只走 `LLM + RAG` 辅助层。
- 保留可审计、可回滚、可人工确认的输出。
- 避免程序侧再维护一套独立的“规则修复”分支。

## 当前原则
- 先用原始 Excel 直接导入或送审。
- 只有在拿到结构化问题后，才触发 `LLM + RAG` 修复。
- 修复输入包含当前块数据、文档上下文、RAG 命中、结构化报错。
- 证据不足时输出 `manual_review`，不做猜测性自动修改。
- 已有显式业务值时，仍保留保护策略，例如 `溶解浓度(uM)` 默认不允许 LLM 直接覆盖。

## 当前流程
1. 读取 Excel，切分 review block。
2. 对每个 block 做 RAG 检索。
3. 调用 LLM 输出结构化建议。
4. 按置信度决定 `auto_fix` 或 `manual_review`。
5. 产出 `review_audit.json`、修复后的 Excel 和 RAG ingestion 预览。
6. 若修复来自 MES 结构化报错场景，修复后先发客户确认，不直接继续导入。

## 检索方向
- `row`
- `column_issue`
- `error_type`
- `document_field`
- `customer`

推荐优先级：
- 有明确报错时：优先 `column_issue + error_type`
- 需要字段联动时：使用 `row`
- 需要客户偏好时：补充 `customer` 与 `document_field`

## 边界
- 不再维护纯规则自动修复层。
- 不再维护“规则修复后再二次 LLM 修复”的双阶段流程。
- 不让 LLM 输出块外建议。
- 不允许 noop 建议。

## 当前实现落点
- 主流程：`app/services/excel_review_service.py`
- RAG 检索：`app/adapters/rag/local_retriever.py`
- RAG 规则源：`data/rag/mes_import_rules.md`
- 自动修复入口：`scripts/mes_excel_autofix_skill.py`
