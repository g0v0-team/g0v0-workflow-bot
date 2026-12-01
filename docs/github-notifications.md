# GitHub 账号绑定与通知提醒

通过 GitHub OAuth 将成员的 QQ 与 GitHub 账号绑定后，机器人会在 Issue/PR 分配及个人审查请求发生时发送 QQ 私聊通知，并自动执行定时催审、24 小时超时评论以及符合策略时的超时自动批准（Auto-Approve）。

> [!NOTE]
> 本模块依赖数据库持久化绑定与审查状态，启用前请先执行 `LOG_LEVEL=INFO uv run nb orm upgrade`。

## 1. 创建平台应用与所需权限

### 1.1 GitHub OAuth App（用于 `/ghbind` 账号绑定）

需单独注册一个专用的 **GitHub OAuth App**（与下方 GitHub App 相互独立）：

- 创建参考：[创建 OAuth App](https://docs.github.com/zh/apps/oauth-apps/building-oauth-apps/creating-an-oauth-app)
- **Authorization callback URL**：`<github_oauth_base_url>/gh-oauth`（默认基地址 `https://example.com`，对应默认回调 `https://example.com/gh-oauth`）。
- **所需权限（Scope）**：**无需申请任何额外权限**。机器人授权时仅请求空 `scope`，并通过 `GET /user` 读取认证用户的 GitHub ID 与用户名。
- **反向代理与日志安全**：通过 HTTPS 反向代理将 `GET /gh-oauth` 转发至机器人，将部署日志级别设为 `LOG_LEVEL=INFO`，并在反向代理访问日志中**忽略 `/gh-oauth` 的 query 参数**（避免泄露 `code` 和 `state`）。

### 1.2 GitHub App 与 Webhook（用于事件通知、超时评论与自动批准）

与其他 GitHub 功能**可共用同一个 GitHub App**，合并勾选所需权限与事件即可：

- 创建与配置参考：[注册 GitHub App](https://docs.github.com/zh/apps/creating-github-apps/registering-a-github-apps/registering-a-github-app) · [在 GitHub App 中使用 Webhook](https://docs.github.com/zh/apps/creating-github-apps/writing-code-for-a-github-app/using-webhooks-with-github-apps) · [nonebot-adapter-github 配置说明](https://github.com/nonebot/adapter-github)
- **Webhook URL**：`https://<你的域名>/github/webhooks/<app_id>`（详见 [部署与基础配置](deployment.md#3-反向代理与安全建议)）。
- **所需权限（Repository permissions）**：

| 权限项 | 级别 | 说明 |
| --- | --- | --- |
| **Metadata** | Read-only | 基础必需（默认勾选） |
| **Issues** | Read and write | 监听 Issue 分配事件，并在 PR 下发表 24 小时超时评论 |
| **Pull requests** | Read and write | 读取 PR 审查时间线与活跃度，并在满足超时策略时提交 `APPROVE` 审查 |

- **Webhook 订阅事件（Subscribe to events）**：`Issues`、`Pull request`、`Pull request review`、`Pull request review comment`、`Pull request review thread`、`Issue comment`。
- 在 `.env` 中配置 `GITHUB_APPS`（详见 [GitHub AI PR 审查 — 创建 GitHub App](github-ai-review.md#1-创建-github-app-与所需权限)）。

### 1.3 OneBot V11（用于接收 `/ghbind` 与发送私聊通知）

- 接入参考：[NoneBot OneBot V11 连接配置](https://onebot.adapters.nonebot.dev/docs/guide/setup/)
- 支持正向 WebSocket（配置 `ONEBOT_V11_WS_URLS` + `ONEBOT_V11_ACCESS_TOKEN`）或反向 WebSocket（让 OneBot 实现连接 `/onebot/v11/ws`）。
- 若机器人同时接入了多个 OneBot 账号，必须设置 `github_notification_onebot_id` 指定发送私信的 QQ 机器人账号；否则私信不会发出。

## 2. GitHub 账号绑定（`/ghbind`）

- 在 **OneBot QQ 私聊**中向机器人发送 `/ghbind`（前缀跟随 `COMMAND_START`），获取一次性 OAuth 授权链接（使用 PKCE `S256` 校验）。
- 授权链接有效期为 **10 分钟**，仅可使用一次，请勿转发给他人。
- 授权完成后，数据库会将 GitHub ID、用户名与发起绑定的 QQ 号关联保存。
- 同一 QQ 号再次完成授权可更新自身绑定的 GitHub 账号；**每个 GitHub 账号同一时间只能绑定一个 QQ 账号**（若目标 GitHub 账号已被其他 QQ 绑定，会拒绝并提示冲突）。

## 3. 私信通知与审查超时策略

### 生效范围与前提

- 仅监听 `project_assignment_owner` 配置的组织仓库，并复用 `project_assignment_developers` 开发者名单（定义见 [GitHub Project 看板同步](github-project.md#3-配置说明)；即使 `project_assignment_enabled=false` 依然生效）。
- 接收通知的成员必须先通过 `/ghbind` 完成账号绑定。仅针对**个人**审查请求生效，不包含团队（Team）审查请求。

### 实时私信通知

当以下事件发生时，机器人立即向目标成员发送 QQ 私聊通知（包含作者、标题、操作者及直达链接）：

- Issue 或 PR 被分配（Assigned）给某位成员。
- PR 向某位个人成员发起审查请求（Review Requested）。

### 审查定时提醒与 24 小时超时评论

- **定时私聊提醒**：每次个人审查请求发起后的前 **24 小时**内，机器人会在每天 **12:00** 和 **19:00（UTC+8）** 向仍未响应的审查者发送 QQ 私聊催审提醒。
- **停止提醒条件**：一旦该审查者对该 PR 作出公开活动（提交 Review、发表评论等），或审查请求被撤销、PR 被关闭，即停止对其提醒。
- **24 小时超时评论**：若某位被请求审查者在 24 小时内未作任何公开响应，机器人会在该 PR 下发表英文评论提示已超时，并建议作者改请其他审查者。
- **独立计时**：每次新发出的审查请求都会独立计算自己的 24 小时提醒与超时周期。

### 超时自动批准（Auto-Approve）策略

当 PR 长时间无人审查时，满足以下全部条件将触发机器人自动批准（提交英文 `APPROVE` 审查）：

1. **人数门槛**：当前审查轮次内，已向 `project_assignment_developers` 名单中**至少两位不同的开发者**发起过个人审查请求。
2. **24 小时倒计时**：以最近一次向名单内开发者发起的审查请求作为倒计时起点；期间若再请求新的名单内开发者，倒计时重新计算。
3. **批准前校验**：满 24 小时后，机器人会确认最新一次名单内开发者请求仍处于待审状态、PR 仍为打开状态且不是草稿（Draft），且本轮中无任何受邀审查者或名单内开发者介入。

#### 介入与轮次重置规则

- **介入取消自动批准**：任意受邀审查者，或 `project_assignment_developers` 中的其他开发者（非 PR 作者）对 PR 作出公开活动，均会取消本轮的自动批准。
- **未受邀开发者主动介入**：如果一位**未被请求审查**的名单内开发者通过公开 PR 评论或提交 Review 介入了该 PR，原受邀审查者仍会继续收到定时提醒，但机器人发表的 24 小时超时评论中将**省略**"建议改请其他审查者"的提示。
- **开启新一轮审查**：当受邀审查者或名单内其他开发者提交了正式 Review（Approved / Changes Requested / Commented / Dismissed）后，下一次发起个人审查请求会开启**新一轮审查**；上一轮的旧请求停止提醒，且上一轮的审查者不再计入新一轮的"至少两位开发者"门槛。

> [!IMPORTANT]
> - GitHub 仅向机器人暴露**公开**的审查活动；审查者保存的私有草稿审查（Pending Review）在正式提交前无法被机器人感知。
> - 机器人在 GitHub 上发表的超时评论与自动批准说明均使用英文。

## 4. 配置说明

在 `.env` 中配置以下选项：

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `github_oauth_client_id` | 字符串 \| `null` | `null` | 专用 GitHub OAuth App 的 Client ID |
| `github_oauth_client_secret` | 字符串 \| `null` | `null` | 专用 GitHub OAuth App 的 Client Secret |
| `github_oauth_base_url` | HTTP/HTTPS URL | `"https://example.com"` | 机器人对外访问的基地址（拼接 `/gh-oauth` 作为回调地址；不可包含凭据、query 或 fragment） |
| `github_notification_onebot_id` | 字符串 \| `null` | `null` | 发送 GitHub 私信通知所使用的 OneBot 机器人 QQ 号；仅接入单个 OneBot 时可留空，接入多个时必填 |

### 配置示例

```dotenv
# GitHub 账号绑定（专用 OAuth App）
github_oauth_client_id=your_oauth_app_client_id
github_oauth_client_secret=your_oauth_app_client_secret
github_oauth_base_url=https://bot.example.com

# 多 OneBot 实例时指定用于发送私信的机器人 QQ 号
github_notification_onebot_id=10001
```
