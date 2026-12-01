# g0v0-workflow-bot

`g0v0-team` 内部使用的工作流机器人，基于 [NoneBot2](https://nonebot.dev/)、OneBot V11、Discord 与 GitHub 适配器构建，整合跨平台消息桥接与 GitHub 研发协作自动化能力。

## 核心功能

### 消息桥接

- **Discord ↔ QQ 双向互通**：支持多路由消息转发、头像卡片与 Components V2 渲染、双向账号绑定与原生 `@` 提及、跨平台回复引用追踪，以及维护频道转交。
- **Support 类别转发与通知**：支持按 Discord 分类自动转发频道/Forum/线程消息并回传回复，以及 Forum 新帖摘要与新工单提醒。

### GitHub 协作自动化

- **AI PR 代码审查**：基于 `pydantic-ai` 与隔离 Docker 沙箱容器，支持 PR 自动审查、`/review` 按需审查、多轮上下文迭代、错峰调度与自定义模型网关。
- **GitHub Project 看板同步**：自动跟踪组织内的 Issue 与 PR，实时维护总体 `Status` 及每位开发者的个人看板状态字段。
- **账号绑定与审查通知提醒**：支持通过 `/ghbind` 完成 GitHub OAuth 绑定，自动推送分配/审查 QQ 私信通知、定时催审、24 小时超时评论与符合策略时的超时自动批准。

## 快速开始

确保已安装 Python `>= 3.12` 与 [uv](https://docs.astral.sh/uv/)，完成基础环境与所需功能的 `.env` 配置后执行：

```bash
uv sync
LOG_LEVEL=INFO uv run nb orm upgrade
uv run nb run
```

Linux 环境可使用 `./install-service.sh` 安装并启动用户级 `systemd` 服务。基础部署与反向代理配置请参阅 [部署与基础配置](docs/deployment.md)，各功能所需的第三方平台应用创建与权限清单见下方对应文档。

## 文档目录

### 部署与运维

| 文档 | 说明 |
| --- | --- |
| [部署与基础配置](docs/deployment.md) | 环境要求、基础 `.env` 配置、反向代理路径与安全建议、数据库迁移与 `systemd` 部署 |

### 消息桥接

| 文档 | 说明 |
| --- | --- |
| [Discord ↔ QQ 桥接](docs/discord-qq-bridge.md) | Discord Bot 与 OneBot V11 创建及权限、双向路由配置、消息渲染与提及/回复规则、`/dc` / `/to_maintainer` / `/bridge` 指令、Support 类别转发与通知 |

### GitHub 工作流

| 文档 | 说明 |
| --- | --- |
| [GitHub AI PR 审查](docs/github-ai-review.md) | GitHub App / Webhook 创建及权限、自动与 `/review` 手动审查、Docker 沙箱队列、错峰调度、内置 Provider 与自定义网关配置 |
| [GitHub Project 看板同步](docs/github-project.md) | GitHub App / Webhook 创建及权限、Project V2 字段准备、Issue 与 PR 状态自动流转规则及配置 |
| [GitHub 账号绑定与通知提醒](docs/github-notifications.md) | GitHub OAuth App / GitHub App / OneBot 创建及权限、`/ghbind` 绑定、分配与审查私信通知、定时催审、24 小时超时评论与自动批准策略 |
