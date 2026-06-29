# Testing Guidelines

测试目录约定：

```text
tests/
  unit/
  integration/
  fixtures/
```

规则：
- `unit`：模块级测试
- `integration`：跨模块流程测试
- `fixtures`：测试用样例文件和假数据

要求：
- 新模块必须对应新增测试目录或测试文件
- pytest 命名应按功能域拆分，而不是按脚本文件名简单堆叠
- 长流程模块需要至少一个 happy path 测试和一个失败路径测试

