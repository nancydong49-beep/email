---
name: email-mes-order-agent
description: 自动处理客户邮件，实现附件解析、MES下单、询价回复、订单确认与MES回写的完整业务流程。适用于邮箱驱动的订单自动化系统，包括询价识别、直接下单判断、订单追踪与状态管理。
version: "1.0"
author: system
---

# Email MES Order Agent Skill

## Overview
- 订单驱动流程，邮件作为触发器
- 收件、解析、MES下单、意图识别、回信、确认追踪、MES回写

## Data Model

### Email Table (`emails.db`)
- `message_id`
- `from_email`
- `subject`
- `body_content`
- `quoted_history`
- `attachments`
- `cc`
- `in_reply_to`
- `references`
- `related_order_no`
- `is_processed`

### Order Table (`orders.db`)
- `order_no`
- `price`
- `customer_email`
- `source_message_id`
- `status`

### Order Status
- `NEW`
- `待确定`
- `已下单`
- `MES已确定`

### 约束
- 不使用独立“待确认表”作为业务主状态来源
- 询单客户后续邮件直接依据 `orders.db` 追踪
- 询单客户第二次及后续邮件不再重复进入 MES
- 不在步骤2和步骤5维护“待执行确认列表”
- 每轮末统一处理 `status=已下单` 的订单执行 MES 订单确认
- 附件修正确认状态并回 `emails.db` 邮件记录，不再维护独立 Excel 队列
- 运行态只接受 SQLite：`emails.db` / `orders.db`

## Workflow

### Step 1 邮件收集
- 扫描未读邮件并写入 `emails.db`
- 初始：`is_processed=false`

### Step 2 MES解析与建单
- 成功：创建/更新 `orders.db`，状态 `NEW`
- 失败：标记待办、保持未读，不建单
- 若原始导入返回 MES 结构化校验错误：
  - 生成 LLM + RAG 修复附件
  - 先发客户确认
  - 客户确认后再继续后续流程

### Step 3 意图识别与回复
- `INQUIRY`：`quote/price/cost/can you/could you/how much` => 回复模板A，订单状态 `待确定`
- `DIRECT_ORDER`：`proceed/confirm/go ahead/arrange` => 回复模板B，订单状态 `已下单`

### Step 4 待确定订单追踪
- 匹配条件：同发件人 + 同订单号/同线程
- 命中确认关键词：`confirm/proceed/ok/go ahead/yes`
- 回复“已开始安排合成”，订单状态 `已下单`
- 邮件 `is_processed=true`
- 未确认但继续询单：直接使用订单表中的 `order_no/price` 回复，不走 MES

### Step 5 MES回写
- 每轮末统一扫描 `orders.db` 中 `status=已下单` 的订单
- 执行 Dynegene“订单确认”
- 成功后状态更新为 `MES已确定`

## Current Implementation Paths
- 主脚本：`scripts/quote_reply_skill.py`
- 邮件表：`data/runtime/emails.db`
- 订单表：`data/runtime/orders.db`
