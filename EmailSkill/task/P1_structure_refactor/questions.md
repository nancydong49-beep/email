# Questions To Confirm

以下问题需要业务确认后才能正式迁移：

1. `skill_reply` 目录中哪些属于长期业务资产，哪些只是运行态缓存？
2. `output` 是否只用于自动修复输出，还是也承载报价单导出等其他业务产物？
3. `rag_kb` 是否允许后续被多业务共用，还是仅服务 Excel 修复？
4. `testfile` 中的 Excel 样例是否允许迁移到 `tests/fixtures`？
5. `EMAIL_MES_ORDER_AGENT.md`、`mes-order-import.md`、`SKILL.md` 是否都应归档到 `docs/`？
6. 未来如果引入新的调试产物，是否也应统一纳入 `data/output` 或 `data/logs`？
