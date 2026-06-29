# P4 LangChain Integration

目标：
- 评估并规划项目中适合接入 LangChain 的部分
- 明确哪些模块值得改造，哪些模块不建议接入

原则：
- LangChain 只用于减少 LLM/RAG 样板代码和编排复杂度
- 不用于替代业务规则、Excel patch 校验、Playwright 页面自动化

当前已落地：
- 已在 `app/adapters/llm` 引入统一 chat gateway
- `autofix decision` 与 `intent classification` 已复用同一 LLM 调用入口
- LangChain 为可选 backend，默认仍走原生实现
- 已补 `pyproject.toml` 统一依赖管理
- 已补 LangChain retriever 兼容 adapter，但未替换现有本地 RAG 主实现
- `autofix decision` 已补专用 LangChain chain adapter
