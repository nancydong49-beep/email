# Email MES Quote Skill

脚本入口：`scripts/quote_reply_skill.py`

## 这个 Skill 做什么

自动处理企业邮箱中的订单邮件，完成：

1. 读取未读邮件与 Excel 附件
2. 导入 Dynegene/MES
3. 报价导出与清洗
4. 按客户意图自动回信
5. 跟踪待确定订单的后续确认邮件
6. 统一执行 MES 订单确认

## 何时使用

- 收到客户邮件附件（Excel）需要自动导入/报价/回复
- 需要把“询单 -> 客户确认 -> 已下单 -> MES已确定”串成闭环
- 需要自动把导入失败邮件移到待办邮箱

## 依赖与前置条件

- Python 3.12+
- 可访问 IMAP/SMTP：阿里企业邮箱
- 可访问 Dynegene/MES HTTP 接口
- 依赖包（至少）：`openpyxl` `requests`

## 必要环境变量

```bash
export ALIYUN_EMAIL='your_mail@domain.com'
export ALIYUN_EMAIL_PASSWORD='your_imap_smtp_auth_code'
```

可选：

```bash
export ALIYUN_EMAIL_FOLDER='INBOX'
export ALIYUN_TODO_FOLDER='待办邮件'
export SKILL_DOWNLOAD_DIR="$PWD/data/input"
export SKILL_EXPORT_DIR="$PWD/data/output"
export SKILL_GUEST_MESSAGE_PATH="$PWD/data/runtime/guest_message.xlsx"
export SKILL_SALES_LIST_PATH="$PWD/data/runtime/SalesList.xlsx"
export SKILL_EMAILS_STORE_PATH="$PWD/data/runtime/emails.db"
export SKILL_ORDERS_STORE_PATH="$PWD/data/runtime/orders.db"
export MES_FIX_LLM_API_URL='http://127.0.0.1:8000/v1/chat/completions'
export MES_FIX_LLM_MODEL='Qwen3.5-35B-A3B'
export MES_FIX_LLM_API_KEY='EMPTY'
export INTENT_LLM_API_URL='http://127.0.0.1:8000/v1/chat/completions'
export INTENT_LLM_MODEL='Qwen3.5-35B-A3B'
export INTENT_LLM_API_KEY='EMPTY'
export CUSTOMER_REVISION_LLM_API_URL='http://127.0.0.1:8000/v1/chat/completions'
export CUSTOMER_REVISION_LLM_MODEL='Qwen3.5-35B-A3B'
export CUSTOMER_REVISION_LLM_API_KEY='EMPTY'
```

## 运行方式

初始化运行态模板：

```bash
python3 scripts/init_runtime_templates.py
```

单次执行：

```bash
python3 scripts/quote_reply_skill.py \
  --web-url http://mes.internal.example \
  --web-user your_mes_user \
  --web-password your_mes_password
```

轮询执行（可选）：

```bash
python3 scripts/quote_reply_skill.py \
  --web-url http://mes.internal.example \
  --web-user your_mes_user \
  --web-password your_mes_password \
  --poll-interval-seconds 10
```

## 执行流程（代码当前行为）

### Step 0：先处理“待确定”订单后续邮件

- 从 `orders.db` 中读取状态=`待确定` 订单
- 扫描未读邮件
- 仅在以下条件命中同一订单：
  - `In-Reply-To/References` 命中订单 `source_message_id`
  - 或主题包含订单号
- 若正文表达确认下单：
  - 回复“已开始安排合成”模板
  - 订单状态改为 `已下单`
- 若未确认或否定：不回复，不改订单状态（但邮件去重处理）

### Step 1：处理新订单邮件（含 Excel）

- 下载未读附件邮件中的 Excel
- 跳过 `emails.db` 中已处理过的 `message_id`
- 通过 MES API 导入生产订单 Excel

### 导入失败规则（更新）

导入阶段流程改为：

1. 先用原始附件直接导入 MES
2. 若失败且 MES 返回结构化校验错误，调用 `scripts/mes_excel_autofix_skill.py` 执行一次 LLM + RAG 定点修复
3. LLM + RAG 修复后，不直接继续导入生产流程，必须先回传客户确认附件
4. 只有客户确认后，才继续后续报价/回信流程
5. 若客户回邮要求继续修改，正文语义与 Excel patch 都只由 `CUSTOMER_REVISION_LLM_*` / `MES_FIX_LLM_*` 对应的 LLM 抽取；不再使用规则回退解析 patch

导入失败判定信号：

- MES 接口返回 `失败/错误/异常`
- 无法识别订单号或生产订单 ID

若原始导入失败且未返回结构化校验错误，或 LLM + RAG 修复过程异常：

- 不执行报价、不回信、不改订单状态
- 执行“移待办”步骤
- `emails.db` 标记为已处理，避免反复重试同一失败邮件

### Step 2：报价与回信

- 报价流程：生成报价单 -> 价格计算 -> 持久化价格 -> 导出中文版
- 清洗 Excel 并保留原始副本
- 意图识别（两层）：
  - 第一层：关键词快速判定
  - 第二层：复杂语义调用大模型判定（条件句/否定/模糊表达）
  - 返回：`label`、`confidence`、`reason`、`action`
- 分类标签：
  - `direct_order`：回复已安排合成模板，订单状态=`已下单`
  - `inquiry` 或 `unclear`：回复询单模板，订单状态=`待确定`
  - `negative_or_cancel`：不自动回复，保留人工跟进

### Step 5：统一 MES 订单确认

- 汇总 `orders.db` 中状态=`已下单` 的订单
- 通过 `GET /api/production-order/confirmed/{productionOrderNumber}/{user}` 执行确认
- 仅确认成功的订单改为 `MES已确定`
- 单个订单失败不影响整轮其余订单继续确认

## 状态模型

订单状态：

- `NEW`
- `待确定`
- `已下单`
- `MES已确定`

辅助运行态文件：

- `emails.db`：邮件去重与处理记录主存储
- `orders.db`：订单主状态来源
- `guest_message.xlsx`：客户主数据与默认业务员映射
- `SalesList.xlsx`：客户是否可直接合成策略表
- 附件修正确认状态：并回 `emails.db` 的邮件 payload，不再单独维护 `pending_confirmations.xlsx`

运行态要求：

- 运行态存储只接受 SQLite `.db` 文件
- 旧 `emails.json` / `orders.json` 不再作为兼容输入

## 产物目录

- 附件下载：`./data/input`
- 报价导出：`./data/output`
- 邮件表：`./data/runtime/emails.db`
- 订单表：`./data/runtime/orders.db`
