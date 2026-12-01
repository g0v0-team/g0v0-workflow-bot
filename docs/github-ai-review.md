# GitHub AI PR 审查

基于 `pydantic-ai` 与隔离的 Docker 沙箱容器，为白名单仓库中的 Pull Request 自动或按需执行只读静态代码审查，并在 GitHub 上发表英文审查总结、问题分级（`CRITICAL` / `HIGH` / `MEDIUM` / `LOW`）行内评论及修复建议（GitHub Suggestion）。

## 1. 创建 GitHub App 与所需权限

本功能通过 GitHub App 接收 PR 事件并发表审查评论（若同时启用 Project 同步或通知提醒，**可共用同一个 GitHub App**，只需合并勾选权限和事件）。

- 创建与配置参考：[注册 GitHub App](https://docs.github.com/zh/apps/creating-github-apps/registering-a-github-apps/registering-a-github-app) · [在 GitHub App 中使用 Webhook](https://docs.github.com/zh/apps/creating-github-apps/writing-code-for-a-github-app/using-webhooks-with-github-apps) · [nonebot-adapter-github 配置说明](https://github.com/nonebot/adapter-github)
- **Webhook URL**：`https://<你的域名>/github/webhooks/<app_id>`（建议配置 Webhook Secret 校验签名，并通过反向代理放行，详见 [部署与基础配置](deployment.md#3-反向代理与安全建议)）。
- **所需权限（Repository permissions）**：

| 权限项 | 级别 | 说明 |
| --- | --- | --- |
| **Metadata** | Read-only | 基础必需（默认勾选） |
| **Issues** | Read and write | 发表与更新 PR 审查状态及总结评论 |
| **Pull requests** | Read and write | 读取 PR 信息并发表行内审查评论 |
| **Contents** | Read-only | 推荐，供 Agent 通过 GitHub API 读取仓库文件内容 |

- **Webhook 订阅事件（Subscribe to events）**：`Pull request`、`Issue comment`。
- **安装与凭据**：生成私钥（`.pem`），将 App 安装到需要审查的仓库，并在 `.env` 中配置 `GITHUB_APPS`：

```dotenv
GITHUB_APPS='[{"app_id":"123456","private_key":["-----BEGIN RSA PRIVATE KEY-----","...","-----END RSA PRIVATE KEY-----"],"webhook_secret":"YOUR_WEBHOOK_SECRET"}]'
```

- **其他环境前提**：宿主机需运行 Docker 守护进程并安装 `docker` CLI（首次审查自动通过仓库根目录的 `Dockerfile` 构建 `agent-workflow-image` 镜像），并提前执行 `uv run nb orm upgrade`。

## 2. 工作机制与使用方式

### 触发方式

仅对配置在 `review_repos` 白名单中的仓库生效：

- **自动触发**：当非草稿（non-draft）PR 创建，或从草稿转为可审查（Ready for review）时自动入队。
- **手动触发**：在 PR 评论区发送 `/review`，或附加特定关注点 `/review <补充审查要求>`（指令前缀跟随 NoneBot 的 `COMMAND_START`）。

### 动态更新与取消

- **编辑指令评论**：编辑已发送的 `/review ...` 评论时，会自动更新待执行任务的补充要求；如果审查正在运行，会以高优先级向运行中的 Agent 注入最新要求。
- **删除评论或关闭 PR**：删除对应的 `/review` 评论或关闭 PR 时，会自动移出队列并取消正在进行的审查。
- **新请求覆盖**：同一 PR 收到新的审查请求时，会替换或取消该 PR 先前排队/运行中的旧任务。

### 迭代审查与容器管理

- **多轮上下文继承**：每次审查的对话历史、Commit SHA、PR 标题与描述会持久化到数据库。后续迭代审查会自动对比前后改动，并核查之前提出的问题是否已修复。
- **外部依赖仓库**：若当前 PR 描述中明确说明审查依赖另一个仓库的特定分支或 PR，Agent 可在容器内通过只读浅克隆检查对应外部代码。
- **单仓库串行容器**：每个仓库共享一个持久化 Docker 容器（`agent-workflow-{owner}-{repo}`），同仓库多个 PR 按队列串行处理；容器连续闲置 **3 天**后，每小时定时任务会自动清理容器与该仓库的历史审查记录。
- **中断恢复与限流重试**：队列持久化在数据库中，服务重启后中断的任务会优先续跑。遇到模型限流或套餐配额耗尽时，会自动识别重置时间并在 PR 下发表暂停通知等待重试；普通瞬时错误最多自动重试 5 次。
- **错峰执行（可选）**：启用 `review_need_off_peak=true` 后，仅在非高峰时段运行审查（以北京时间 `Asia/Shanghai` 计，工作日 `09:00–12:00` 与 `14:00–18:00` 为高峰期，其余时段及周末为非高峰期）；高峰期内提交的任务会自动排队并在 PR 评论区提示等待。

## 3. 配置说明

所有配置项在 `.env` 中设置（不区分大小写，以下展示字段原名）：

| 配置项 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `review_enabled` | 布尔值 | `true` | AI PR 审查总开关。设为 `false` 并重启后关闭自动审查、`/review` 指令与队列消费；未完成队列任务会保留，重新启用后自动恢复。不影响 GitHub 通知与审查提醒 |
| `provider` | 字符串 \| `null` | `"deepseek"` | 内置 [Pydantic AI](https://pydantic.dev/docs/ai/) 模型提供商名称（如 `deepseek`、`openai` 等） |
| `review_base_url` | 字符串 \| `null` | `null` | 自定义 OpenAI 兼容网关地址。**配置后优先级高于 `provider`**。启用审查时，`provider` 与 `review_base_url` 至少须配置其一 |
| `review_model` | 字符串 | `"deepseek-flash"` | 审查所使用的模型名称 |
| `review_api_key` | 字符串 \| `null` | `null` | 传递给模型提供商或网关的 API Key。使用内置 `provider` 且省略此项时，将回退使用该提供商标准的环境变量鉴权（如 `DEEPSEEK_API_KEY`） |
| `review_thinking` | 字符串 \| 布尔值 | `"high"` | 模型思考深度配置（`ThinkingLevel`，如 `"high"`、`"medium"`、`"low"`、`false` 等，取决于模型支持） |
| `review_repos` | JSON 字符串数组 | `[]` | 允许审查的仓库白名单，**必须填写完整的 `owner/repo` 格式** |
| `review_need_off_peak` | 布尔值 | `false` | 是否仅在非高峰时段执行审查 |
| `review_request_limit` | 正整数 \| `null` | `1000` | 每轮审查增加的模型请求数上限。累计上限为 `review_request_limit × 当前审查轮次`（第 1 轮 1000、第 2 轮 2000，依此类推），历史轮次消耗计入累计值；设为 `null` 可禁用上限 |

## 4. 配置示例

### 使用内置 DeepSeek 提供商

保持 `review_base_url` 未设置，通过 `DEEPSEEK_API_KEY`（或 `review_api_key`）提供密钥：

```dotenv
review_enabled=true
provider=deepseek
review_model=deepseek-flash
DEEPSEEK_API_KEY=your_deepseek_api_key
review_repos='["g0v0-team/example-repo"]'
review_need_off_peak=false
review_request_limit=1000
```

### 使用自定义 OpenAI 兼容网关

设置 `review_base_url` 后将优先走该网关并覆盖 `provider`：

```dotenv
review_enabled=true
review_base_url=https://gateway.example.com/v1
review_api_key=your_api_key_here
review_model=your_model_here
review_repos='["g0v0-team/example-repo"]'
```

### 仅关闭 AI 审查（保留其他 GitHub 功能）

```dotenv
review_enabled=false
```

修改开关后重启机器人即可生效。
