---
name: mes-order-import
description: 通过 MES HTTP API 完成单条 Excel 导入、报价单生成、价格计算与报价单导出。
---

# MES 单条订单导入

## 目标

当前流程已改为纯 API 调用，不再依赖浏览器页面、标签定位或 Playwright。

支持的动作：

1. 导入单条 Excel，生成生产订单
2. 可选创建报价单
3. 可选计算价格与运费
4. 可选导出中文版报价单并自动清洗 Excel
5. 导入失败且拿到 MES 结构化报错时，可执行一次 `LLM + RAG` Excel 自动修复；修复后先生成客户确认附件

## 脚本入口

- 文档：`docs/mes-order-import.md`
- 脚本：`scripts/mes_order_import.py`

## 前置条件

- Python 3.11+
- 可访问 Dynegene/MES HTTP 接口
- Excel 文件已保存在本地

可用环境变量：

```bash
export DY_WEB_URL='http://mes.internal.example'
export DY_WEB_USER='your_mes_user'
export DY_WEB_PASSWORD='your_mes_password'
```

## 运行方式

仅导入生产订单：

```bash
cd EmailSkill
python scripts/mes_order_import.py \
  --excel /absolute/path/to/file.xlsx
```

导入失败后执行一次 `LLM + RAG` 自动修复；修复后返回待客户确认结果：

```bash
cd EmailSkill
python scripts/mes_order_import.py \
  --excel /absolute/path/to/file.xlsx \
  --retry-with-autofix
```

导入成功后创建报价单：

```bash
cd EmailSkill
python scripts/mes_order_import.py \
  --excel /absolute/path/to/file.xlsx \
  --generate-quote-sheet
```

导入成功后执行完整报价导出：

```bash
cd EmailSkill
python scripts/mes_order_import.py \
  --excel /absolute/path/to/file.xlsx \
  --export-quote-xlsx
```

## 当前实现约定

- 生产订单通过 `POST /api/production-order/file/{type}/{creator}` 导入
- 报价单通过 `POST /api/quote-order` 创建
- 价格计算流程是：
  - `PUT /api/quote-order/calc-price/{quoteOrderNumber}/{discount}`
  - `PUT /api/quote-order/updatePrice/{quoteOrderNumber}`
- 运费计算通过 `PUT /api/quote-order/calc-freight/{quoteOrderNumber}/{freight}`
- 中文版报价单通过 `GET /api/quote-order/export-QUOTE/{quoteOrderNumber}/0` 导出
- 导出后自动清洗报价单：
  - 删除 `碱基单价` `碱基总价` `修饰费` `防污染工艺费` `报告费` `合计金额`
  - 将 `限价后合计金额` 改名为 `合计金额`
- 同时保留一份 `_原始文件` 副本
- 若触发 `LLM + RAG` 修复，命令输出 `customer_review_required=true` 和修正附件路径，便于后续发客户确认
- 命令结束时输出 JSON，便于被邮件流程或外部脚本接入

## 成功判定

- 接口调用返回成功
- 若导入成功，返回 `production_order_number`
- 若启用报价流程，返回 `quote_order_number`
- 若启用导出，返回 `quote_export_path`

## 失败判定

以下任一情况都视为失败：

- 登录失败
- Excel 导入接口返回错误
- 创建报价单失败
- 价格计算失败
- 报价单导出失败
- 自动修复后仍无法导入

特殊分支：

- 若 `LLM + RAG` 修复成功，但按照业务规则必须先客户确认：
  - 返回 `status=customer_review_required`
  - 返回 `reviewed_attachment_path`
  - 不直接继续导入 MES

## 输出结果

成功示例：

```json
{
  "ok": false,
  "status": "customer_review_required",
  "excel": "/abs/path/example.xlsx",
  "retry_excel": "/abs/path/example_fixed.xlsx",
  "customer_review_required": true,
  "reviewed_attachment_path": "/abs/path/example_fixed.xlsx",
  "review_summary_lines": [
    "第13行 5'修饰：5'FAM -> 5'6-FAM"
  ],
  "used_autofix": true
}
```

失败示例：

```json
{
  "ok": false,
  "excel": "/abs/path/example.xlsx",
  "error": "Excel 导入接口返回错误",
  "used_autofix": false
}
```
