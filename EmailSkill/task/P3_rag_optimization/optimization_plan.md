# Optimization Plan

已落地：

1. 分块召回
- 规则文档按规则条目切块
- 历史案例按单条记录切块
- 客户偏好按客户维度切块
- 列映射按字段维度切块

2. 多级检索
- 第一层：多 query 生成（global / issue / error_type / row / field / customer）
- 第一层补充：query token 通过轻量倒排索引做候选裁剪
- 第二层：按 query-source 定向加权
- 第三层：按 metadata 与 source budget rerank

3. Query 改造
- 不再只用整单 query
- 已增加：
  - 订单级 document query
  - 行级 query
  - 字段级 query
  - 错误类型 query
  - 客户维度 query

4. 案例库治理
- 增加去重机制
- 已增加错误标签推断
- 已增加字段标签推断
- 已支持客户标签读取

5. 程序守卫
- 检索只是建议来源
- 最终 patch 仍由程序白名单和字段规则约束
- 检索日志现在已落地 `document_context / rag_summary / rag_hits.match_summary / retrieval_stats`
- Excel 读取与 patch 写回现在都支持多 sheet 主表自动识别，不再假定首 sheet 就是订单主表

下一步建议：
1. 如果历史案例库继续增大，可以把倒排索引持久化或做增量刷新
2. 如果要提升可解释性，可在日志里额外落地更细的 `why_selected` 文本摘要
3. 如果存在更复杂的 sheet 模板差异，需要增加 sheet 级规则或模板识别
