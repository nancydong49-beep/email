# Module Split Plan

建议优先拆分模块：

1. Excel Autofix
- 表头识别
- Excel 读取/写回
- patch 校验与应用
- 修复日志输出

2. RAG
- 文档装载
- chunk 构建
- 检索器
- 历史案例写入

3. LLM
- Qwen 客户端
- prompt 组装
- 结构化输出解析

4. MES Import
- 登录
- 页面导航
- 导入动作
- 结果提取
- 调试产物

5. Email/Order Workflow
- 邮件解析
- 附件路由
- 订单状态推进
- 回复策略

目标模块关系：
- route -> service -> adapter/repository
- domain 和 schemas 不依赖 adapter
