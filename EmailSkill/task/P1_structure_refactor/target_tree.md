# Target Tree

建议的目标目录：

```text
EmailSkill/
  app/
    main.py
    api/
      routes/
    core/
    domain/
    schemas/
    services/
    adapters/
      llm/
      rag/
      mes/
      excel/
    repositories/
  scripts/
  tests/
    unit/
    integration/
    fixtures/
  data/
    input/
    output/
    logs/
    rag/
    runtime/
  docs/
  task/
  dev_standards/
```

目录职责：
- `app`: 真实服务代码
- `scripts`: 仅保留开发辅助脚本和一次性工具脚本
- `tests`: pytest 测试与测试数据
- `data/input`: 输入文件与待处理附件
- `data/output`: 结构化输出结果
- `data/logs`: 运行日志
- `data/rag`: RAG 知识源
- `data/runtime`: 运行态 JSON、缓存、状态文件
- `docs`: 产品/流程文档

