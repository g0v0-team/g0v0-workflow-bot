# 部署与基础配置

本文介绍 `g0v0-workflow-bot` 的环境准备、基础 `.env` 配置、反向代理、数据库迁移与服务启动方式。各功能所需的第三方平台应用（GitHub App / OAuth App / Discord Bot / OneBot V11）创建入口与权限清单，请参阅对应功能文档。

## 1. 环境要求

- **Python**：`>= 3.12`，依赖与命令统一由 [uv](https://docs.astral.sh/uv/) 管理。
- **数据库**：兼容 **SQLite**（本地开发默认）与 **PostgreSQL**（生产环境推荐，项目已内置 `nonebot-plugin-orm[postgresql]`）。
- **Docker**（仅启用 [GitHub AI PR 审查](github-ai-review.md) 时需要）：宿主机需运行 Docker 守护进程并安装 `docker` CLI。首次执行审查时，机器人会自动基于仓库根目录的 `Dockerfile` 构建 `agent-workflow-image` 镜像。
- **HTTPS 公网入口**（启用 GitHub Webhook、GitHub OAuth 绑定或 OneBot 反向 WebSocket 时需要）：通过 Nginx、Caddy 等反向代理转发至 NoneBot 监听端口。

## 2. 基础 `.env` 配置

在项目根目录创建 `.env`（或对应环境文件），配置通用运行参数：

```dotenv
# NoneBot2 驱动与监听配置
DRIVER=~fastapi+~aiohttp
HOST=127.0.0.1
PORT=8080
LOG_LEVEL=INFO

# 指令前缀（若已有配置，请确保包含 "/" 和 "!"）
COMMAND_START='["/","!"]'

# 数据库连接（可选；留空时使用 nonebot-plugin-orm 默认 SQLite）
# PostgreSQL 示例：
# SQLALCHEMY_DATABASE_URL=postgresql+asyncpg://user:password@127.0.0.1:5432/g0v0_bot
```

> [!NOTE]
> 数据库详细配置项（如连接池参数等）可参考 [nonebot-plugin-orm 文档](https://github.com/nonebot/plugin-orm)。项目同时内置了 `nonebot-plugin-sentry`，如需错误上报可在 `.env` 中按需补充 Sentry 配置。

## 3. 反向代理与安全建议

将外部 HTTPS 流量代理到 NoneBot 监听端口（如 `http://127.0.0.1:8080`），按实际启用的功能放行对应路径：

| 路径 | 方法 / 协议 | 用途 |
| --- | --- | --- |
| `/github/webhooks/<app_id>` | `POST` | 接收 GitHub App Webhook 事件 |
| `/gh-oauth` | `GET` | 接收 GitHub OAuth 授权回调 |
| `/onebot/v11/ws` | `WebSocket` | 接收 OneBot V11 反向 WebSocket 连接（仅反向 WS 模式需要） |

> [!IMPORTANT]
> 启用 GitHub OAuth 绑定时，请将日志级别设为 `LOG_LEVEL=INFO`，并在反向代理配置中**禁止记录 `/gh-oauth` 请求的查询参数**（避免在访问日志中泄露 `code` 和 `state`）。

## 4. 安装依赖、迁移数据库与启动

### 4.1 安装依赖并升级数据库

首次部署或每次拉取包含表结构变更的代码后，务必先执行数据库迁移再启动服务：

```bash
uv sync
LOG_LEVEL=INFO uv run nb orm upgrade
```

### 4.2 前台运行

```bash
uv run nb run
```

### 4.3 使用 systemd 后台部署（Linux）

仓库提供了用户级 `systemd` 服务安装脚本 [install-service.sh](../install-service.sh)。完成 `uv sync` 与数据库迁移后执行：

```bash
./install-service.sh
```

该脚本会自动生成并启动 `~/.config/systemd/user/g0v0-workflow-bot.service`，进程异常退出后会在 5 秒后自动重启。可使用以下命令查看状态和日志：

```bash
systemctl --user status g0v0-workflow-bot.service
journalctl --user -u g0v0-workflow-bot.service -f
```

## 5. 按需配置各功能与第三方应用

基础环境就绪后，根据需要启用的功能完成对应平台应用的创建、权限授予与 `.env` 配置：

- [Discord ↔ QQ 桥接](discord-qq-bridge.md)（Discord Bot 与 OneBot V11 创建及权限）
- [GitHub AI PR 审查](github-ai-review.md)（GitHub App、Webhook 权限与模型配置）
- [GitHub Project 看板同步](github-project.md)（GitHub App、Webhook 权限与 Project 字段）
- [GitHub 账号绑定与通知提醒](github-notifications.md)（GitHub OAuth App、GitHub App 与 OneBot V11 配置）
