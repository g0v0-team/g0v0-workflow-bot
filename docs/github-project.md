# GitHub Project 看板同步

自动将目标 GitHub 组织下的 Issue 与 Pull Request 纳入指定的 GitHub Project V2，并根据创建、分配、关联 PR、请求审查与关闭/合并等事件，实时同步总体 `Status` 与每位开发者的个人看板状态。

## 1. 创建 GitHub App 与所需权限

本功能通过 GitHub App 接收仓库事件并读写组织 Project V2（若同时启用 AI 审查或通知提醒，**可共用同一个 GitHub App**，只需合并勾选权限和事件）。

- 创建与配置参考：[注册 GitHub App](https://docs.github.com/zh/apps/creating-github-apps/registering-a-github-apps/registering-a-github-app) · [在 GitHub App 中使用 Webhook](https://docs.github.com/zh/apps/creating-github-apps/writing-code-for-a-github-app/using-webhooks-with-github-apps) · [nonebot-adapter-github 配置说明](https://github.com/nonebot/adapter-github)
- **Webhook URL**：`https://<你的域名>/github/webhooks/<app_id>`（建议配置 Webhook Secret 校验签名，并通过反向代理放行，详见 [部署与基础配置](deployment.md#3-反向代理与安全建议)）。
- **所需权限（Permissions）**：

| 权限类别 | 权限项 | 级别 | 说明 |
| --- | --- | --- | --- |
| Organization | **Projects** | Read and write | 读取并更新组织 Project V2 条目与状态字段 |
| Repository | **Metadata** | Read-only | 基础必需（默认勾选） |
| Repository | **Issues** | Read-only | 读取 Issue 信息与关联 PR 引用 |
| Repository | **Pull requests** | Read-only | 读取 PR 信息、关联 Issue 与审查请求状态 |

- **Webhook 订阅事件（Subscribe to events）**：`Issues`、`Pull request`、`Pull request review`。
- **安装与凭据**：生成私钥（`.pem`），将 App 安装到目标组织的仓库中，并在 `.env` 中配置 `GITHUB_APPS`：

```dotenv
GITHUB_APPS='[{"app_id":"123456","private_key":["-----BEGIN RSA PRIVATE KEY-----","...","-----END RSA PRIVATE KEY-----"],"webhook_secret":"YOUR_WEBHOOK_SECRET"}]'
```

### GitHub Project V2 字段要求

目标 Project V2 中必须提前建好以下 **单选（Single Select）** 字段与对应选项，否则同步时会因缺少字段或选项而报错：

1. **总体状态字段**：字段名必须为 `Status`，至少包含以下选项：
   - `To Do`
   - `In Progress`
   - `Pending Review`
   - `Done`
2. **开发者个人状态字段**：为 `project_assignment_developers` 名单中的**每一位开发者**创建一个同名 Single Select 字段（字段名必须与配置的 GitHub 用户名完全一致），至少包含以下选项：
   - `To Do`
   - `In Progress`
   - `Pending Review`
   - `Pending Your Review`
   - `Done`

## 2. 状态流转规则

本功能仅同步 `project_assignment_owner` 组织下、且涉及 `project_assignment_developers` 名单内开发者（或已在看板中）的 Issue 与 PR。

### Issue 流转规则

| 触发场景 | 总 `Status` | 相关开发者个人字段 |
| --- | --- | --- |
| 名单内开发者创建 Issue，或 Issue 被分配给名单内开发者 | `To Do` | 作者 / Assignee → `To Do` |
| 名单内开发者提交了与该 Issue 关联（closing reference）的开放 PR | `In Progress` | 作者 / Assignee / 关联 PR 作者 → `In Progress` |
| Issue 关闭 | `Done` | 所有曾归属/当前归属的开发者 → `Done` |

### Pull Request 流转规则

| 触发场景 | 总 `Status` | 相关开发者个人字段 |
| --- | --- | --- |
| 名单内开发者创建 PR，或 PR 被分配给名单内开发者 | `In Progress` | 作者 / Assignee → `In Progress` |
| 向名单内开发者发出个人审查请求（Review Request） | `Pending Review` | 作者 / Assignee → `Pending Review`；被请求审查者 → `Pending Your Review` |
| 审查完成或撤销审查请求 | 若不再有其他待审开发者则恢复 `In Progress` | 清除对应审查者的 `Pending Your Review`（若其不是作者或 Assignee，则清空其字段） |
| PR 关闭或合并 | `Done` | 所有相关开发者 → `Done` |

> [!NOTE]
> 对于打开状态的 Issue 或 PR，如果某位名单内开发者被取消分配且不再担任作者、关联 PR 作者或待审者，其个人字段会自动清空。

## 3. 配置说明

该功能默认启用（默认指向 `g0v0-team` 的 Project 6）。可在 `.env` 中调整以下配置：

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `project_assignment_enabled` | 布尔值 | `true` | 是否启用 Project 看板自动同步，设为 `false` 可关闭 |
| `project_assignment_owner` | 字符串 | `"g0v0-team"` | 目标 GitHub 组织名（同时被 [GitHub 通知与审查提醒](github-notifications.md) 复用） |
| `project_assignment_number` | 正整数 | `6` | 组织下的 GitHub Project V2 编号 |
| `project_assignment_developers` | JSON 字符串数组 | `["MingxuanGame","telecomadm1145","GooGuJiang","CloneWith","chenjintang-shrimp"]` | 纳入追踪的开发者 GitHub 用户名名单（同时被 [GitHub 通知与审查提醒](github-notifications.md) 复用） |

### 配置示例

```dotenv
project_assignment_enabled=true
project_assignment_owner=g0v0-team
project_assignment_number=6
project_assignment_developers='["dev-a","dev-b","dev-c"]'
```

如需关闭看板同步，仅保留其他 GitHub 功能：

```dotenv
project_assignment_enabled=false
```
