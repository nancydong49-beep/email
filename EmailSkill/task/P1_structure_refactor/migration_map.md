# Migration Map

建议迁移映射：

| 当前路径 | 目标路径 | 说明 |
| --- | --- | --- |
| `Scripts/mes_excel_autofix_skill.py` | `app/services` + `scripts` | 业务逻辑下沉到 `app`，CLI 入口保留在 `scripts` |
| `Scripts/mes_order_import.py` | `app/services` + `app/adapters/mes` + `scripts` | 页面自动化适配层拆分 |
| `Scripts/quote_reply_skill.py` | `app/services` + `app/adapters` | 拆成邮件/MES/报价/附件等模块 |
| `rag_kb/*` | `data/rag/*` | 统一 RAG 数据目录 |
| `output/*` | `data/output/*` | 统一输出目录 |
| `log/*` | `data/logs/*` | 统一日志目录 |
| `skill_reply/emails.json` | `data/runtime/emails.db` | 运行态邮件存储（SQLite） |
| `skill_reply/orders.json` | `data/runtime/orders.db` | 运行态订单存储（SQLite） |
| `skill_reply/*.json` | `data/runtime/*` | 其他运行态数据 |
| `testfile/*` | `tests/fixtures/*` 或 `data/input/sample/*` | 区分测试样例和真实输入 |
| 根目录 md 文档 | `docs/` | 统一文档管理 |

迁移顺序建议：
1. 先创建目录
2. 再抽公共模型和配置
3. 再拆 service 和 adapter
4. 最后迁移 CLI 脚本入口
