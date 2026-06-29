# Chunking Strategy

当前实现：

Excel 读取前置：
- workbook 会先在所有 sheet 中识别“最佳主表”
- 主表识别优先命中包含 `引物ID` 的表头行
- 上下文读取与 patch 写回都基于同一个主表选择逻辑
- 运行日志会记录实际命中的 `sheet_name`

规则库：
- 一个规则条目一个 chunk
- 按 Markdown 标题拆 section，再按编号/项目符号拆 rule item
- 每个 chunk 携带 `chunk_id` `section_title` `field_scope` `error_types`

历史案例库：
- 一条 fix 记录一个 chunk
- 去重后入库，避免同类历史修复反复污染召回
- 每个 chunk 补充 `column_name` `row_number` `field_scope` `error_types` `customer_key`

客户偏好库：
- 一个客户一组 chunk
- 客户命中时高权重召回
- 未命中时仅保留 `default` 客户偏好作为兜底上下文

列名/修饰映射表：
- 一个标准字段一个 chunk
- 一个标准修饰规则一个 chunk

当前召回策略：
- 全局 query：表头级上下文
- document query：订单级上下文（客户姓名、客户单位、订单号/ID、收货信息等）
- issue query：结构化错误级上下文
- error_type query：错误类型级上下文
- row query：单行上下文
- field query：字段级上下文
- customer query：客户维度上下文

当前 rerank 策略：
- 词项重叠比例打分，不再只看 overlap 数量
- 按 `source_type` 做基础优先级加权
- 按 `query_type -> source_type` 做定向加权
- 命中 `column_name / field_scope / error_types / customer_key` 时追加 metadata bonus
- 按知识源预算做多源召回，避免 top-k 被单一来源占满
- knowledge chunk 在加载时预计算 token，避免每轮检索重复分词
- query token 会先通过轻量倒排索引裁剪候选 chunk，再进入打分阶段
- 返回 `match_summary`，用于解释该 chunk 为什么被召回
- 返回 `retrieval_stats`，用于记录候选规模和 query 数量
