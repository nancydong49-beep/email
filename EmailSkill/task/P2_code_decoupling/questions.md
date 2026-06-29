# Questions To Confirm

1. 邮件处理是否仍然是这个项目的主入口，还是后续只保留 Excel 修复和 MES 导入？
2. `quote_reply_skill.py` 中哪些逻辑是必须保留的主业务，哪些只是历史工具函数？
3. FastAPI 首期是否需要真实对外服务，还是只作为内部 API 层？
4. 是否接受把“邮件驱动流程”和“Excel 修复流程”拆成两个独立 service？
5. 是否需要数据库，还是继续使用本地 JSON/文件作为 repository？

