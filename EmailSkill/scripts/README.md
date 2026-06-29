# Scripts

本目录用于保留轻量 CLI 包装脚本和一次性运维脚本。

约定：
- 业务逻辑应下沉到 `app/`
- 旧 `Scripts/` 口径已统一到当前 `scripts/`
- CLI 仅负责参数解析和服务调用

支持级别：

正式生产入口：
- `quote_reply_skill.py`：邮件订单自动化主入口，包装 `app.cli.email_order_cli`
- `run_email_order_flow.sh`：命令行一次性运行完整邮件订单流程，可读取 env 文件并封装常用路径
- `run_email_order_flow.sh start|stop|restart|status|logs`：后台轮询运维入口，默认使用 `data/runtime/` 作为运行态目录
- `rotate_email_order_logs.sh`：运行日志轮转脚本，可配合 systemd timer 使用
- `mes_order_import.py`：单条 Excel 导入与报价导出的正式 CLI 入口
- `init_runtime_templates.py`：初始化 `guest_message.xlsx` 与 `SalesList.xlsx` 模板
- `runtime_store_admin.py`：查看 `emails.db` / `orders.db` 健康状态、执行 SQLite 备份、导出 JSON 快照

内部业务辅助脚本：
- `mes_excel_autofix_skill.py`：供 `app.adapters.mes.page_actions` 和相关流程调用的 Excel 自动修复 CLI；保留脚本形式是为了独立进程执行，不作为主用户入口宣传

运维 / 调试工具：
- `mes_api_client.py`：通过 HTTP API 直接访问 MES，封装登录 AES-CBC 加密和动态 token 请求头，适合接口排障与手工验证

开发烟测工具：
- `local_llm_full_flow_smoke.py`：只用于本地 LLM 链路冒烟验证，不属于生产流程

命令行运行完整流程：

```bash
cp deploy/systemd/email_order_flow.env.example data/runtime/email_order_flow.env
# 编辑 data/runtime/email_order_flow.env 后执行
scripts/run_email_order_flow.sh
```

循环执行：

```bash
scripts/run_email_order_flow.sh --poll-seconds 60
```

后台运行：

```bash
scripts/run_email_order_flow.sh start --poll-seconds 60
scripts/run_email_order_flow.sh status
scripts/run_email_order_flow.sh logs
scripts/run_email_order_flow.sh stop
```
