# Integration Scope

适合 LangChain 的部分：
- prompt 模板管理
- 结构化输出解析
- retriever 封装
- chain 编排
- LLM 客户端抽象

不适合优先接入的部分：
- Excel 读写
- patch 校验与落盘
- Playwright 页面操作
- 文件系统目录管理

建议接入方式：
- 先在 `app/adapters/llm` 和 `app/adapters/rag` 中局部接入
- 保证 service 层不直接依赖 LangChain 的具体实现
- 用接口隔离，避免后续锁死框架

当前实现状态：
- 已新增统一入口：`app/adapters/llm/chat_gateway.py`
- 已新增专用 chain：
  - `app/adapters/llm/langchain_autofix_chain.py`
- 已接入模块：
  - `app/adapters/llm/qwen_client.py`
  - `app/services/intent_classifier.py`
- 已新增 LangChain retriever adapter：
  - `app/adapters/rag/langchain_retriever.py`
- 已补项目依赖管理：
  - `pyproject.toml`
- 当前 backend 策略：
  - `MES_FIX_LLM_BACKEND=native|langchain|auto`
  - `INTENT_LLM_BACKEND=native|langchain|auto`
- 默认值：
  - `native`
- fallback 规则：
  - `auto`：优先 LangChain，失败回退原生实现
  - `langchain`：只走 LangChain，失败返回空结果
  - `native`：只走原生实现

当前未接入：
- `app/adapters/rag` 仍保持本地原生实现
- `services` 层仍不直接依赖 LangChain
- Excel/MES/Playwright 适配层不接 LangChain
- `intent classification` 仍走 generic gateway，尚未单独封装成 LangChain chain
