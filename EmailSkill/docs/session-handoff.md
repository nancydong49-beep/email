# EmailSkill Session Handoff

更新时间：2026-04-20

## 当前目标

本项目是邮件驱动的订单自动化流程：

1. 扫描未读邮件并下载 Excel 附件
2. Excel 预处理
3. MES API 导入
4. 若 MES 校验失败，走 RAG + 本地 LLM 自动修复
5. 修复成功后给客户发送修正附件确认邮件
6. 客户回复“修改没问题/可以继续”后，用修正后的 Excel 再导入 MES
7. 导出报价、清洗报价单、按原始邮件意图回复客户
8. 不明确或失败的邮件移入待办，并记录待办原因

## 关键运行命令

前台执行一轮完整流程：

```bash
cd /home/data/nancy_dong/diffAPP/EmailSkill
scripts/run_email_order_flow.sh
```

后台运行：

```bash
scripts/run_email_order_flow.sh start --poll-seconds 60
scripts/run_email_order_flow.sh status
scripts/run_email_order_flow.sh logs
scripts/run_email_order_flow.sh stop
```

脚本默认读取：

```text
data/runtime/email_order_flow.env
```

后台 PID 和日志：

```text
data/runtime/email_order_flow.pid
data/runtime/email_order_flow.log
```

## 当前配置

当前 `data/runtime/email_order_flow.env` 已修正为代码实际读取的 LLM 变量名，不再使用 `*_VALUE` 后缀。

本地 LLM 配置：

```text
MES_FIX_LLM_API_URL=http://127.0.0.1:8000/v1/chat/completions
MES_FIX_LLM_MODEL=Qwen3.5-35B-A3B
INTENT_LLM_API_URL=http://127.0.0.1:8000/v1/chat/completions
CUSTOMER_REVISION_LLM_API_URL=http://127.0.0.1:8000/v1/chat/completions
```

当前 `127.0.0.1:8000` 是本机 `vllm` 服务，不是外部云 API。

MES 地址已从模板占位符改为真实地址：

```text
DY_WEB_URL=http://192.168.2.43:3060/login
```

## 已完成的关键改动

### 1. Review Console 展示邮件流程概览

页面：

```text
/excel/reviews/ui
```

新增展示：

- 流程邮件总数
- 已处理邮件数
- 移入待办邮件数
- 待办原因汇总
- 最近移入待办的邮件和原因

相关文件：

```text
app/api/templates/excel_reviews_console.html
app/services/email_order_service.py
app/repositories/runtime_store.py
app/services/email_order_steps.py
app/services/followup_confirmation_service.py
```

### 2. 移入待办时记录原因

新增运行态字段：

```text
moved_to_todo
todo_reason
todo_folder
todo_moved_at
```

入口函数：

```text
app/repositories/runtime_store.py::mark_email_moved_to_todo
```

历史上已经移入待办、但当时未记录 `todo_reason` 的邮件无法还原原因；新流程会记录。

### 3. 导入 MES 前补默认 OD

规则：

```text
读取 Excel 后、导入 MES 前：
如果同一数据行的“每管OD值”和“每管nmole值”同时为空，
则把“每管OD值”补成数字 2。
```

如果 `每管nmole值` 已有值，例如 `1`，则不会补 OD。

相关函数：

```text
app/adapters/excel/workbook.py::fill_default_od_when_quantity_missing
```

调用位置：

```text
app/services/email_order_steps.py::_import_excel_via_api
app/services/mes_order_import_service.py::_run_once
```

### 4. MES 提示但无实际修改，不再进待办

东华大学案例中，MES 提示 RNA 序列中的 T 已按 U 处理，但 LLM 给出的建议新旧值相同：

```text
current_value == suggested_value
```

现在这类 no-op 建议会被过滤，不进入：

```text
all_suggestions
manual_review_suggestions
```

因此不会把 audit 状态打成 `manual_review`。

相关函数：

```text
app/services/excel_review_service.py::_is_noop_suggestion
```

### 5. 命令行脚本

新增：

```text
scripts/run_email_order_flow.sh
deploy/systemd/email_order_flow.env.example
```

脚本支持：

```text
run/start/stop/restart/status/logs
--env-file
--poll-seconds
--dry-run
--show-command
```

### 6. 只按附件识别引物下单邮件

新增可选开关：

```text
--attachment-filter-primer-order-only
SKILL_ATTACHMENT_FILTER_PRIMER_ORDER_ONLY=1
```

开启后，邮件入口过滤只看 Excel 附件结构，不看正文。满足以下条件才进入后续流程：

```text
Excel 可读
存在“订单表格”数据上下文
至少命中一个引物相关列
```

当前识别的引物相关列包括：

```text
引物种类
5'修饰
3'修饰
纯化方式
碱基数
每管OD值
每管nmole值
干粉/液体
溶解浓度(uM)
```

不满足条件的附件邮件会：

```text
跳过后续 MES / RAG / 回复流程
在运行态记为 ignored_non_primer_attachment
统一移动到固定目录“待办邮件”
在目标目录中保持未读，便于后续人工查看
```

引物邮件在处理过程中如果失败，例如：

```text
MES 导入失败且无法自动修复
报价/导出/清洗失败
交期规则未命中
附件修正确认后的继续流程失败
待确定订单确认流程失败
```

会统一移动到固定目录：

```text
引探待处理
```

相关文件：

```text
app/adapters/excel/workbook.py
app/services/email_order_steps.py
app/services/email_order_service.py
app/cli/email_order_cli.py
app/api/routes/email_orders.py
app/schemas/email_orders.py
```

## 最近一次实际流程结果

执行：

```bash
scripts/run_email_order_flow.sh
```

结果：

```text
下载附件: data/input/20260420/待办_2.xlsx
客户单位: 东华大学
MES 原始导入: 失败，返回 6 处校验问题
RAG + LLM 自动修复: 成功
输出文件: data/output/东华大学/待办_2_reviewed.xlsx
回复邮件: 已发送给 1264465302@qq.com
当前状态: awaiting_customer_revision
```

对应 audit：

```text
data/output/东华大学/待办_2_review_audit.json
```

摘要：

```text
status: success
applied_changes: 5
manual_review_suggestions: 0
```

自动修改：

```text
第13行 溶解浓度(uM): 空 -> 10
第14行 溶解浓度(uM): 空 -> 10
第15行 溶解浓度(uM): 空 -> 10
第13行 5'修饰: 5'FAM -> 5'6-FAM
第19行 溶解浓度(uM): 空 -> 10
```

这不是最终下单完成状态，而是等待客户确认修正附件。客户回复“修改没问题/可以继续”后，下轮流程会继续。

## 客户确认修正后的意图判断

分两层：

### 判断客户是否确认修正没问题

使用客户最新回复邮件正文：

```text
reviewed_mail.body_text
```

来源：

```text
app/adapters/mail/imap_download.py::extract_mail_text
app/services/customer_revision_service.py::handle_customer_revision_loop
```

该层判断：

```text
revision_request / confirmed_ok / unclear
```

### 确认后决定后续业务回复模式

客户说“修改没问题”只代表附件修正通过，不能代表客户是直接下单还是询价。

因此系统会优先读取原始下单邮件正文：

```text
origin_record["body_content"]
```

相关函数：

```text
app/services/email_order_steps.py::resolve_attachment_review_intent_step
```

它决定：

```text
direct_order -> direct_synthesis
其他/询价 -> inquiry_confirm
```

## 可视化页面

如果需要打开 Review Console：

```bash
python -m uvicorn app.main:app --host 0.0.0.0 --port 8010
```

远程浏览器访问时，本地机器执行 SSH 转发：

```bash
ssh -N -L 18010:127.0.0.1:8010 nancy_dong@192.168.2.179
```

浏览器打开：

```text
http://127.0.0.1:18010/excel/reviews/ui
```

如果看到：

```text
channel 3: open failed: connect failed: Connection refused
```

说明服务器上的目标端口没有服务在监听。

## 当前注意事项

1. 不要把 `DY_WEB_URL` 改回 `mes.internal.example`，那只是模板占位符。
2. 如果后台模式启动前没有设置 `--poll-seconds`，`start` 默认使用 60 秒轮询。
3. 本地 LLM 依赖 `127.0.0.1:8000` 的 `vllm` 服务。
4. `data/runtime/email_order_flow.env` 是本机真实配置，含敏感信息，不应提交。
5. 若希望只处理引物订购单邮件，可在 `data/runtime/email_order_flow.env` 中设置 `SKILL_ATTACHMENT_FILTER_PRIMER_ORDER_ONLY=1`。
6. 当前工作区里有多处未提交改动；继续开发前先查看 `git status --short`。

## 验证记录

已跑过：

```text
python -m pytest tests/unit
162 passed
```

针对 no-op MES 提示改动，额外验证过东华大学真实文件：

```text
status: success
auto_apply_count: 5
manual_review_count: 0
applied_change_count: 5
```

针对附件过滤改动，已跑过：

```text
python -m pytest tests/unit/excel/test_workbook.py tests/unit/services/test_email_order_steps.py tests/unit/cli/test_email_order_cli.py tests/unit/api/test_email_orders_route.py tests/unit/services/test_email_order_service.py
35 passed
```
