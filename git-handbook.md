# Git 操作手册（AI 协作通用）

## Summary

这是一份面向“AI 辅助写代码 / 多代理并行开发”的 Git 实操手册，目标是让改动可审查、可回滚、可协作、可部署，并把 `main` 长期保持在可运行状态。

## Key Facts

- Git 的价值不在“记命令”，而在把 AI 的改动放进可控的版本历史：可对比、可撤销、可合并。
- 最常用的能力是查看与审查：`git status`、`git diff`、`git log`。
- 推荐频繁做“小步可运行提交”，每个里程碑都能回到一个干净状态。
- 涉及远端协作时，不要随意重写历史；更安全的撤销方式通常是 `git revert`。
- 秘钥与环境变量必须避免进入提交历史（例如 `.env` 需要被忽略）。
- 多模型/多代理并行时，worktree 可以让多个独立工作目录同时存在，最后挑一个合回主线。

## Details

### 总原则（适用于所有项目）

- `main` 永远保持可运行、可部署。
- 新工作永远从分支（或 worktree 分支）开始，合并走 PR（即使是个人项目也建议这样做）。
- 每次让 AI 改完一段，先看 `diff` 再提交；不要把“没看过的改动”一次性推上去。
- 每个里程碑都要能通过你自己的最小验证（例如能启动、核心流程能走通）。

### 安全底线（必须执行）

- `.env`、API Key、私钥、Token 永远不要提交到 Git（哪怕是私有仓库也不安全，因为历史能被翻出来）。
- 确认 `.gitignore` 覆盖敏感文件与本地构建产物（例如 `node_modules`、`.env*` 等）。

### 一次性初始化（每个项目一次）

```bash
git init
git add .
git commit -m "chore: initial"
git branch -M main

# 连接远端（GitHub）
git remote add origin <repo-url>
git push -u origin main
```

### 日常循环（最常用，最关键）

1. 先审查再提交

```bash
git status
git diff
```

2. 暂存与提交一个“能跑”的小里程碑

```bash
git add .
git commit -m "feat: <milestone>"
git push
```

3. 什么时候该提交

- AI 完成了一个可运行的最小功能点时。
- 你修完一个明确的 bug，且确认不影响主流程时。
- 你准备切换到下一个方向（防止上下文丢失）时。

### 回滚与撤销（不要把自己困住）

#### 本地撤销最近一次提交（保留改动）

```bash
git reset --soft HEAD~1
```

适用场景：你刚提交但想把提交拆分、改提交信息或补一点小改动。

#### 远端已推送或多人协作时的撤销（推荐）

```bash
git revert <commit-hash>
git push
```

适用场景：提交已经共享给他人或已经在 GitHub 上了，避免破坏历史。

#### 关于 `git reset --hard`

- 这是“抹掉本地改动并回到过去”，风险很高，非必要不使用。
- 如果你确实要用，先确认没有重要未提交改动（否则会丢失）。

### 远端同步（GitHub 协作基本功）

- 获取远端更新（更谨慎的第一步）：

```bash
git fetch
```

- 获取并自动合并：

```bash
git pull
```

- 推送你的提交到远端：

```bash
git push
```

当出现冲突（merge conflict）时：

- 先用 IDE 的冲突视图理解“本地 vs 远端”差异。
- 可以让 AI 帮你解读冲突和建议合并方案，但最终仍要你确认结果是否符合预期。

### 分支 + PR（让 main 永远干净）

#### 开新功能分支

```bash
git switch -c feat/<name>
```

#### 推送并创建 PR

```bash
git push -u origin feat/<name>
```

PR 的建议做法：

- PR 只做一件事，变更范围越小越好审查。
- PR 描述里写清楚：做了什么、怎么验证、风险点。
- 合并策略优先考虑 “Squash and merge”，让 `main` 的历史更干净（这是通用建议，是否采用取决于你的团队习惯）。

### 多代理并行（worktree：同一功能多实现，挑最好）

适用场景：你想让不同模型/代理各自实现同一个功能，然后你挑一个最满意的版本合回主线。

1. 保证主线是最新的

```bash
git switch main
git pull
```

2. 为两个方案创建两个独立工作目录

```bash
git worktree add ../wt-a feat/<name>-a
git worktree add ../wt-b feat/<name>-b
```

3. 分别在 `../wt-a` 与 `../wt-b` 中工作、提交、推送，然后用 PR 合并你选择的那一个

4. 完成后清理 worktree

```bash
git worktree remove ../wt-a
git worktree remove ../wt-b
```

注意：

- worktree 共享同一个 `.git` 仓库，但工作目录彼此隔离。
- 每个 worktree 都应有自己的分支，避免互相覆盖。

### 部署前检查清单（以 Web 项目为例）

- 在合并到 `main` 前跑最小验证（示例）：
  - `npm run lint`
  - `npm run build`
- 部署平台（例如 Vercel）通常支持：
  - 从 GitHub 导入仓库
  - 配置环境变量（这些要放在平台配置里，不要进 Git）
  - 每个 PR 生成预览环境，先验收预览再合并上线

### 与 AI 协作时的“强制要求”模板（建议直接贴给代理）

```md
你在改代码前先做这些：
1) 用 git diff 告诉我你打算改哪些文件、为什么改
2) 分步骤提交：每一步都能运行，且用清晰 commit message
3) 遇到不确定点先提问，不要大范围重构
4) 任何涉及安全/密钥/认证/支付的改动都要显式说明风险与对策
```

### Notes On Interpretation

- 文档原始内容以 Cursor/多代理工作流为例讲解 Git，但这里把流程抽象成“适用于所有项目”的操作规范。
- “PR 只做一件事”“小步可运行提交”“先 fetch 再 merge”等属于从原文主旨（可控、可审查、可回滚、可部署）推导出的实践建议（推论）。

## Open Questions

- 你希望默认使用哪种合并策略（merge / squash / rebase）作为个人项目的长期风格？
- 你的项目类型里，哪些需要固定的“最小验证命令”（例如 lint/build/test）？
- 是否要为常见栈（Next.js、Python、Go）补充一段更具体的“部署前检查模板”？

## Related

- [vibecoding-guide.md](./vibecoding-guide.md)

## Sources

- [raw/knowlege/vb_git](../raw/knowlege/vb_git)

