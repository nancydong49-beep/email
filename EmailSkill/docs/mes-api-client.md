# MES HTTP API Client

这个客户端用于直接调用 Dynegene/MES 的 HTTP 接口，不再依赖浏览器自动化。

定位：
- 运维 / 调试工具
- 适合接口排障、认证验证、手工回放请求
- 不属于主业务生产入口

已验证的接口行为：
- 登录实际地址是 `POST /api/user/login`
- 登录密码来自前端 AES-CBC 加密
- 当前前端固定使用：
  - key: `0123456789abcdef`
  - iv: `abcdef0123456789`
  - padding: `Pkcs7`
  - 输出: Base64
- 后续请求头不是固定 `satoken`
  - 应使用登录响应里的 `data.token.tokenName` 和 `data.token.tokenValue`
  - 当前系统返回的是 `x-token`

## 安装

```bash
cd EmailSkill
pip install -e .
```

## 用法

脚本位置：
- `scripts/mes_api_client.py`

默认连接：
- 从 `MES_BASE_URL` / `DY_WEB_URL` 读取
- 用户名从 `MES_USERNAME` / `DY_WEB_USER` 读取
- 密码从 `MES_PASSWORD` / `DY_WEB_PASSWORD` 读取

### 1. 登录

```bash
cd EmailSkill
python scripts/mes_api_client.py login
```

### 2. 查询生产订单

```bash
cd EmailSkill
python scripts/mes_api_client.py request GET /production-order --query page=0 --query size=10
```

查询已确认订单：

```bash
python scripts/mes_api_client.py request GET /production-order --query page=0 --query size=10 --query state=CONFIRMED
```

### 3. JSON 创建生产订单

```bash
cd EmailSkill
python scripts/mes_api_client.py create-production-order --body-file /path/to/production_order.json
```

请求体至少应包含 `productionType`，其余字段要按你当前的 MES 业务模板补齐。下面只是最小骨架，不代表一定能通过后端校验：

```json
{
  "productionType": "SINGLE",
  "items": []
}
```

具体字段结构请以你当前业务模板为准，脚本会原样提交 JSON。

### 4. Excel 导入生产订单

```bash
cd EmailSkill
python scripts/mes_api_client.py import-production-order --type SINGLE --creator MW --file /path/to/order.xlsx
```

默认 multipart 字段名是 `file`。如果后端环境不同，可以改成：

```bash
python scripts/mes_api_client.py import-production-order --type SINGLE --creator MW --file /path/to/order.xlsx --field-name uploadFile
```

### 5. 基于生产订单创建报价单

```bash
cd EmailSkill
python scripts/mes_api_client.py create-quote-order --production-order-id 10900
```

如果后端需要额外字段，可以提供 JSON 文件叠加：

```bash
python scripts/mes_api_client.py create-quote-order --production-order-id 10900 --body-file /path/to/quote_extra.json
```

### 6. 计算报价

前端实际是两步：
- 先调用 `calc-price`
- 再调用 `updatePrice` 持久化

脚本已经把这两步封装成一个命令：

```bash
cd EmailSkill
python scripts/mes_api_client.py calc-quote-price --quote-order-number YW2604070001 --discount 1.0
```

如果你习惯按百分比理解：
- `100%` 对应 `1.0`
- `95%` 对应 `0.95`

### 7. 发送任意已认证请求

```bash
cd EmailSkill
python scripts/mes_api_client.py request GET /user
python scripts/mes_api_client.py request GET /production-order/10900
python scripts/mes_api_client.py request POST /quote-order --body-file /path/to/body.json
```

发送 multipart：

```bash
python scripts/mes_api_client.py request POST /production-order/file/SINGLE/MW --form-file file=/path/to/order.xlsx
```

### 8. 计算运费

```bash
cd EmailSkill
python scripts/mes_api_client.py calc-quote-freight --quote-order-number YW2604070001 --freight 15
```

### 9. 一次跑完整报价流程

会顺序执行：
- 创建报价单
- 计算价格
- 持久化价格
- 计算运费（如果 `--freight` 非 0）

```bash
cd EmailSkill
python scripts/mes_api_client.py create-quote-pipeline --production-order-id 10901 --discount 1.0 --freight 15
```
