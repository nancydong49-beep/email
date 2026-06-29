# Questions To Confirm

1. LangChain 接入目标更偏向：
   - 标准化 RAG
   - 标准化 LLM 调用
   - 构建 Agent 工作流
2. 是否接受新增 LangChain 依赖及其版本管理成本？
3. 后续是否计划支持多个模型供应商，而不只是 Qwen？
4. 是否要求 LangChain 改造后仍保留纯原生实现作为 fallback？

当前按默认假设已采取：
- 优先目标：标准化 LLM 调用
- 保留纯原生 fallback
- 暂不把 Agent 工作流引入业务主链

仍待确认：
- LangChain 依赖最终放到哪里管理（`requirements.txt` / `pyproject.toml` / 内部镜像）
- 是否后续要把本地 RAG 检索器也包装成 LangChain retriever 接口
