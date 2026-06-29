# Docs

本目录用于集中管理产品说明、流程文档、运行说明和迁移文档。

当前依赖管理：
- 项目使用 `pyproject.toml`
- 基础安装：`pip install -e .`
- API 运行依赖：`pip install -e .[api]`
- 测试依赖：`pip install -e .[test]`
- LangChain 可选依赖：`pip install -e .[langchain]`
- 完整开发依赖：`pip install -e .[dev]`

MES 接口直连文档：
- `docs/mes-api-client.md`

Excel 修复策略文档：
- `docs/excel-fix-strategy.md`

当前会话交接上下文：
- `docs/session-handoff.md`

运行态目录约定：
- `data/input/`：下载或接收的原始 Excel
- `data/output/`：报价导出、复核输出和其他业务产物
- `data/logs/`：过程日志和辅助诊断文件
- `data/runtime/`：`emails.db`、`orders.db`、`guest_message.xlsx`、`SalesList.xlsx` 等运行态状态文件和本机配置数据

状态说明：
- `orders.db` 是订单主状态来源
- `emails.db` 是邮件去重与处理记录主存储
- 附件修正确认状态已并回 `emails.db` 的邮件 payload，不再单独维护 `pending_confirmations.xlsx`

运行态存储说明：
- 运行态只使用 SQLite：`emails.db`、`orders.db`
- 运行态管理命令和业务代码都要求 `.db` 路径
- 旧 `emails.json` / `orders.json` 不再作为兼容输入；如需保留历史数据，请先显式导出或转换后再接入

模板初始化：
- 可执行 `python3 scripts/init_runtime_templates.py`
- 默认会在 `data/runtime/` 下生成：
  - `guest_message.xlsx`
  - `SalesList.xlsx`

运行态数据库运维：
- 可执行 `python3 scripts/runtime_store_admin.py status`
- 可执行 `python3 scripts/runtime_store_admin.py backup`
- 可执行 `python3 scripts/runtime_store_admin.py export-json`
- 默认同时处理 `data/runtime/emails.db` 和 `data/runtime/orders.db`

API 运行约定：
- `/email-orders/run`、`/mes/import` 不再从请求体接收邮箱或 MES 凭据
- 邮箱凭据由服务端环境变量提供：`ALIYUN_EMAIL`、`ALIYUN_EMAIL_PASSWORD`
- MES 凭据由服务端环境变量提供：`DY_WEB_URL`、`DY_WEB_USER`、`DY_WEB_PASSWORD`
- 请求体中的路径字段仅作为 `data/` 目录内的可选覆盖项；不传时使用服务端默认路径

脚本入口边界：
- 正式生产入口：`scripts/quote_reply_skill.py`、`scripts/run_email_order_flow.sh`、`scripts/rotate_email_order_logs.sh`、`scripts/mes_order_import.py`
- 正式运维入口：`scripts/init_runtime_templates.py`、`scripts/runtime_store_admin.py`
- 内部辅助脚本：`scripts/mes_excel_autofix_skill.py`，用于服务层独立进程执行，不作为主用户入口
- 调试 / 排障工具：`scripts/mes_api_client.py`
- 开发烟测工具：`scripts/local_llm_full_flow_smoke.py`

API 路径边界：
- `/email-orders/*`、`/mes/import`、`/excel/*` 中所有本地路径参数现已限制在项目 `data/` 目录内
- 超出 `data/` 的绝对路径会直接返回 `400`
- 如果设置了 `EMAILSKILL_API_KEY`，除 `/health` 外的 API 请求必须带 `X-API-Key`
- review 相关接口除了 `audit_log_file` 位于 `output_dir` 范围内，还会重新校验 audit payload 中的 `backup_file` / `output_file` 是否仍在允许目录内

版本控制边界：
- `data/rag/` 继续作为可提交知识库目录
- `data/runtime/`、`data/output/`、`data/logs/`、`data/test_runs/` 默认视为本机运行态，不应直接提交
- `data/input/` 默认视为本机输入目录；如果需要保留可提交样例，请放到 `data/input/sample/`
- 自动化测试使用的稳定样例应放到 `tests/fixtures/`

当前已整理的可提交夹具示例：
- `tests/fixtures/ddpcr_reply_flow/`：脱敏后的邮件报价回复流程样例，包含输入、运行态快照、导出产物和回信样本
