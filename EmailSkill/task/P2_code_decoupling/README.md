# P2 Code Decoupling

目标：
- 按职能拆分现有高耦合脚本
- 将 CLI、API、业务编排、外部依赖、数据模型分层
- 最终由 `app/main.py` 统一完成 FastAPI app 创建和路由注册

当前耦合现状：
- 参数解析、业务编排、Excel 操作、RAG 检索、LLM 调用混在单文件
- Playwright 页面操作和业务流程强耦合
- 邮件处理、报价导出、MES 导入逻辑边界模糊

建议分层：
- `api`: 路由层
- `schemas`: 请求响应模型
- `services`: 用例编排
- `adapters`: 外部能力封装
- `repositories`: 文件或数据存储访问
- `domain`: 核心模型、规则对象、异常

