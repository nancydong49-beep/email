# Main API Plan

`app/main.py` 目标职责：
- 创建 `FastAPI` 实例
- 注册全局中间件
- 注册异常处理
- 注册路由
- 统一配置加载

建议路由：
- `/health`
- `/excel/autofix`
- `/mes/import`
- `/email/process`
- `/orders/{order_no}`

注意：
- 长耗时任务不建议直接写在路由函数内部
- 路由层只做参数校验和调用 service

