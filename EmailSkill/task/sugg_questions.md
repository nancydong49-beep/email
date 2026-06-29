# Suggestion Questions

本文件记录“全项目审查与整改”过程中，不能仅靠代码和现有文档确认的业务问题。

约束：
- 本轮只产出问题清单，不修改业务逻辑。
- 在以下问题得到确认前，不修改对应业务行为。
- 可以继续做只读分析、补充测试结论、拆分后续整改任务。

## 已确认的当前事实

- 项目主目录为 `EmailSkill/`，当前同时存在 `app/`、`scripts/`、`docs/`、`task/`、`data/` 多套结构。
- API、CLI、脚本三类入口并存；`scripts/quote_reply_skill.py` 当前是 `app.cli.email_order_cli` 的包装入口。
- 当前测试结果：在 `EmailSkill/` 下执行 `python3 -m pytest -q`，结果为 `161 passed in 3.98s`。
- Excel 自动修复当前只保留单阶段 `LLM + RAG` 辅助层；原先的程序化规则修复分支已移除。
- `pending_confirmations.xlsx` 不再作为主业务状态来源；附件修正确认状态并回 `emails.db` 的邮件 payload。
- 运行态主存储已统一为 SQLite：`emails.db`、`orders.db`；业务代码和运维脚本不再兼容 `emails.json` / `orders.json` 作为输入。
- API 本地路径参数当前已通过 `app/api/path_guard.py` 限制在项目 `data/` 目录内。
- `/mes/import` 与 `scripts/mes_order_import.py --retry-with-autofix` 已改为：单次 `LLM + RAG` 修复后返回 `customer_review_required`，不再直接继续导入 MES。
- 附件修订循环当前只信 LLM：客户回邮正文的修订意图和 patch 都由 LLM 抽取；LLM 不可用时不会再走规则回退。
- API 当前支持可选 `EMAILSKILL_API_KEY` 鉴权；如果设置该环境变量，则除 `/health` 外的接口必须带 `X-API-Key`。
- `/email-orders/run` 与 `/mes/import` 已改为服务端环境变量读取邮箱 / MES 凭据；请求体不再接收这些敏感字段。
- review 审核相关接口现在会二次校验 audit payload 中的 `backup_file` / `output_file` 是否仍位于允许输出目录。
- 运行态/客户样例文件已从工作区清理并归档到：`/home/data/nancy_dong/archives/emailskill_data_cleanup_20260416_133011.tar.gz`
- `app/core/paths.py` 当前 `SCRIPTS_DIR` 指向小写 `scripts/`，已不再是旧审查记录里的大小写路径问题。
- 项目已删除截图生成与邮件内嵌报价截图能力；相关 API/CLI 参数和夹具也已同步移除。
- `scripts/` 入口边界已收口：
  - 正式生产入口：`quote_reply_skill.py`、`run_email_order_flow.sh`、`rotate_email_order_logs.sh`、`mes_order_import.py`
  - 正式运维入口：`init_runtime_templates.py`、`runtime_store_admin.py`
  - 内部辅助脚本：`mes_excel_autofix_skill.py`
  - 调试 / 排障工具：`mes_api_client.py`
  - 开发烟测工具：`local_llm_full_flow_smoke.py`

## 本轮已确认决策

- 本轮优先目标：先出完整问题清单，不进入代码整改。
- 不再保留 `pending_confirmations.xlsx` 辅助队列作为业务主状态；附件修正确认状态统一并回 `emails.db`。
- MES LLM + RAG 修复后，必须先发客户确认，再继续后续流程。
- 当前 API 只面向本机或内网使用。
- 本轮工作按新任务处理，而不是接着已有 bootstrap 任务直接做。

## 待确认问题

当前没有阻塞本轮整改的业务待确认问题。

## 本轮已记录的主要技术问题

完整清单见：
- `.trellis/tasks/04-15-emailskill-project-audit/issue-list.md`

当前最高优先级问题：
1. `app/` 与 `scripts/` 中仍有较多广义 `except Exception` 边界捕获，后续可继续收窄。

## 等待确认后的执行方式

在以上关键问题确认后，建议按下面顺序继续：

1. 继续逐步收窄宽泛异常处理。
