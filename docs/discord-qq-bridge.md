# Discord ↔ QQ 桥接

实现 Discord 频道与 QQ 群之间的双向消息互通，支持卡片渲染、双向账号绑定与原生 `@` 提及、跨平台回复引用、维护频道消息转交，以及可选的 Support 类别转发与 Forum / 工单通知。

## 1. 创建平台应用与所需权限

请先按 [部署与基础配置](deployment.md) 完成基础环境准备，再完成以下两个平台的接入。

### 1.1 Discord Bot 创建与权限

- 创建与配置参考：[Discord Developer Portal](https://discord.com/developers/applications) · [Discord 开发者入门指南](https://discord.com/developers/docs/getting-started/what-is-a-app) · [nonebot-adapter-discord 配置说明](https://github.com/nonebot/adapter-discord#配置)
- **Privileged Gateway Intents**：在 Developer Portal 的 Bot 页面必须启用 **Message Content Intent**。
- **邀请与目标频道权限**：

| 权限项 | 级别 / 适用场景 | 说明 |
| --- | --- | --- |
| **View Channel** | 必需 | 查看映射频道以及 Support 分类下的频道与线程（Bot 仅能读取有权查看的频道/线程） |
| **Read Message History** | 必需 | 读取消息历史与回复引用原文 |
| **Send Messages** | 必需 | 向映射频道转发 QQ 消息 |
| **Attach Files** | 必需 | 上传转发的图片与 QQ 表情 |
| **Embed Links** | 必需 | 发送带 QQ 头像与正文的卡片消息 |
| **Send Messages in Threads** | 按需 | 需要转发或回复至线程 / Forum 帖子（如 Support 类别回复）时必需 |
| **Mention Everyone** | 按需 | 需要将 QQ 原生 `@全体成员` 映射为真实 `@everyone` 通知时必需（详见 [Discord 提及权限说明](https://docs.discord.com/developers/resources/message#allowed-mentions-object)） |

- **适配器注册**：无需修改 `pyproject.toml`，在 `.env` 中配置 `DISCORD_BOTS` 后，桥接插件会自动注册兼容 Components V2 的 Discord 适配器。

### 1.2 OneBot V11（QQ 机器人）

- 接入参考：[NoneBot OneBot V11 连接配置](https://onebot.adapters.nonebot.dev/docs/guide/setup/)
- 支持两种连接方式：
  - **正向 WebSocket**（如 LLBot）：在 `.env` 中配置 `ONEBOT_V11_WS_URLS` 和 `ONEBOT_V11_ACCESS_TOKEN`。
  - **反向 WebSocket**：省略 `ONEBOT_V11_WS_URLS`，让 OneBot 实现连接机器人的 `/onebot/v11/ws` 路径，并配置一致的 `ONEBOT_V11_ACCESS_TOKEN`。

## 2. 基础桥接配置

在 `.env` 中合并以下配置，将示例中的 Token 与各类 ID 替换为实际值（若已有 `COMMAND_START`，请将 `/` 和 `!` 加入现有列表）：

```dotenv
DRIVER=~fastapi+~aiohttp
COMMAND_START='["/","!"]'

# Discord Bot 配置（可选配 DISCORD_PROXY）
DISCORD_BOTS='[{"token":"YOUR_DISCORD_BOT_TOKEN","intent":{"guilds":true,"guild_messages":true,"message_content":true}}]'
# DISCORD_PROXY=http://127.0.0.1:7890

# OneBot V11 连接配置（反向 WebSocket 部署可省略 ONEBOT_V11_WS_URLS）
ONEBOT_V11_WS_URLS='["wss://llbot.example.com/ws"]'
ONEBOT_V11_ACCESS_TOKEN=YOUR_ONEBOT_TOKEN

# 群与频道映射路由
BRIDGE_ROUTES='[{"qq_bot_id":10001,"qq_group_id":20001,"discord_bot_id":30001,"discord_channel_id":40001}]'
```

### `BRIDGE_ROUTES` 字段说明

`BRIDGE_ROUTES` 接收 JSON 对象数组，支持配置多条映射规则：

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `qq_bot_id` | 正整数 | 是 | — | 登录的 QQ 机器人账号 |
| `qq_group_id` | 正整数 | 是 | — | 目标 QQ 群号 |
| `discord_bot_id` | 正整数 | 是 | — | Discord Bot 的用户 ID |
| `discord_channel_id` | 正整数 | 是 | — | 目标 Discord 频道 ID |
| `qq_to_discord` | 布尔值 | 否 | `true` | 是否自动将 QQ 群普通消息转发到 Discord |
| `maintainer_channel_id` | 正整数 | 否 | `null` | 维护频道 ID，配置后支持 `/to_maintainer` 转交 |

- **关闭自动转发**：将某条路由的 `"qq_to_discord": false` 后，QQ 群普通消息不会自动发往 Discord；群成员仍可直接回复已同步的 Discord 消息，或使用 `/dc <消息>` 主动发送文字与图片。
- **维护频道转交**：配置 `"maintainer_channel_id"` 后，QQ 群成员可通过 `/to_maintainer` 将问题转交到对应维护频道；维护人员在该频道直接回复该转交消息，回复会自动送回原 QQ 群。

## 3. 消息格式、提及与回复机制

### 消息展示与媒体同步

- **QQ → Discord**：
  - 默认发送带 QQ 头像、昵称和正文的卡片（Embed）。
  - 消息中包含真实用户提及、频道引用或 `@全体成员` 时，自动切换为 **Components V2 卡片**，引用在原句中生效，头像显示在卡片右侧。
  - 若目标频道拒绝卡片，自动回退为普通文本并保留原位引用。
  - 支持图片、QQ 表情等媒体转发（单张图片/附件上限 10 MiB）。
- **Discord → QQ**：
  - 首行格式为 `[#频道名] 用户名`，下一行起为正文。
  - 支持图片、自定义表情与贴纸（含动图及 Lottie 贴纸自动转换为 GIF，单文件上限 10 MiB）同步。

### 提及与跨平台引用

- **Discord → QQ 引用解析**：Discord 的用户、频道和身份组引用会自动解析为可读名称，无法解析时保留 ID。
- **已绑定账号双向 `@`**：绑定账号后，Discord 的用户提及会在 QQ 群生成原生 `@`，QQ 群中的原生 `@` 也会在 Discord 真实提及对应账号；未绑定目标保留可读名称或 ID。
- **全体提及**：QQ 原生 `@全体成员` 与 Discord 原生 `@everyone` 双向映射。Discord 的 `@here` 及普通文本中的同名文字仅按纯文本转发，不触发通知。实际全体提及生效需目标机器人具备对应权限（参考 [Discord 提及权限说明](https://docs.discord.com/developers/resources/message#allowed-mentions-object)）。
- **QQ 主动引用 Discord 目标**：在 QQ 消息中可使用以下语法查找并引用目标 Discord 服务器中的用户或频道（查找不到唯一目标时保留原文）：
  - 引用用户：`@!用户名`、`@!用户ID`；名称包含空格时使用双引号，如 `@!"显示 名称"`。
  - 引用频道：`#!频道名`、`#!频道ID`。

### 跨平台回复追踪

桥接使用本机器人的数据库持久化双侧消息 ID 映射。在任意一侧直接回复已同步的消息时，机器人会将回复发回来源群或频道，并原生引用对应的原始消息（若原消息已不可用，则附带文字引用摘要）。

## 4. 常用指令

### QQ 群主动发送与转交

以下指令在已映射的 QQ 群中生效，**固定使用 `/` 前缀**：

| 指令 | 说明 |
| --- | --- |
| `/dc <消息>` | 主动向映射的 Discord 频道发送文字或图片（即使关闭了 `qq_to_discord` 也可用）；若同时回复某条同步消息，则发回对应来源频道或线程 |
| `/to_maintainer <内容>` | 将文字或图片转交至路由配置的维护频道（`maintainer_channel_id`） |
| 回复本群消息 + `/to_maintainer` | 将被回复的本群消息原文与图片一并转交至维护频道 |

### 双向账号绑定（`/bridge`）

`bridge` 指令组由 Alconna 解析，前缀跟随 NoneBot 的 `COMMAND_START`（以下示例使用 `/`），仅在已映射的 QQ 群或 Discord 频道内生效：

| 指令 | 使用位置 | 说明 |
| --- | --- | --- |
| `/bridge bind <QQ号>` | Discord 频道 | 发起绑定并生成 8 位一次性验证码（10 分钟内有效） |
| `/bridge bind <Discord唯一用户名>` | QQ 群 | 发起绑定（用户名前可带 `@`），生成 10 分钟有效的验证码 |
| `/bridge confirm <验证码>` | 另一侧平台 | 使用目标账号在对应桥接群或频道确认绑定 |
| `/bridge whoami` | 任意一侧 | 查询当前账号已绑定的另一侧用户 ID |
| `/bridge unbind` | 任意一侧 | 解除当前账号绑定并清理待确认请求 |
| `/bridge help` | 任意一侧 | 查看绑定帮助说明 |

> [!TIP]
> 每个 QQ 账号与每个 Discord 账号均为一对一绑定；如需更换绑定对象，请先执行 `/bridge unbind`。

## 5. 可选：Support 类别转发与通知

除常规频道双向路由外，还可在 `.env` 中配置分类转发（`BRIDGE_CATEGORIES`）与新帖/工单通知（`BRIDGE_NOTIFICATIONS`）：

```dotenv
# 将指定 Discord 分类下的所有频道、Forum 帖子和线程新消息转发到 QQ 群
BRIDGE_CATEGORIES='[{"discord_bot_id":30001,"guild_id":50001,"category_id":60001,"qq_bot_id":10001,"qq_group_id":20001}]'

# 发送指定 Forum 的新帖摘要，以及指定工单分类下新工单的通知
BRIDGE_NOTIFICATIONS='[{"discord_bot_id":30001,"guild_id":50001,"qq_bot_id":10001,"qq_group_id":20001,"forum_channels":{"40002":"举报","40003":"建议"},"ticket_category_id":60002,"ticket_prefix":"ticket-"}]'
```

### `BRIDGE_CATEGORIES` 字段说明

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `discord_bot_id` | 正整数 | 是 | Discord Bot 用户 ID |
| `guild_id` | 正整数 | 是 | Discord 服务器（Guild）ID |
| `category_id` | 正整数 | 是 | Discord 频道分类（Category）ID |
| `qq_bot_id` | 正整数 | 是 | 目标 QQ 机器人账号 |
| `qq_group_id` | 正整数 | 是 | 目标 QQ 群号 |

- 将该分类下频道、Forum 帖子和线程的新消息单向发往 QQ 群，**包含 Bot 和 Webhook 消息**，并附带 Discord 原文链接。
- QQ 群成员直接回复其中某条同步消息时，机器人会将回复发回对应的原频道或线程（需要 Bot 拥有 **Send Messages in Threads** 权限）。

### `BRIDGE_NOTIFICATIONS` 字段说明

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `discord_bot_id` | 正整数 | 是 | — | Discord Bot 用户 ID |
| `guild_id` | 正整数 | 是 | — | Discord 服务器（Guild）ID |
| `qq_bot_id` | 正整数 | 是 | — | 目标 QQ 机器人账号 |
| `qq_group_id` | 正整数 | 是 | — | 目标 QQ 群号 |
| `forum_channels` | JSON 对象 | 否 | `{}` | 需要监听的 Forum 频道映射，格式为 `{"频道ID": "通知标签"}` |
| `ticket_category_id` | 正整数 | 否 | `null` | 工单频道所在的 Discord 分类 ID |
| `ticket_prefix` | 非空字符串 | 否 | `"ticket-"` | 识别新工单文字频道的名称前缀 |

- **Forum 新帖摘要**：检测到 `forum_channels` 中新建公共帖子时，向 QQ 群发送包含标签、标题、发起者、首帖摘要及原帖链接的通知。
- **新工单通知**：检测到 `ticket_category_id` 分类下新建符合 `ticket_prefix` 前缀的文字频道时，向 QQ 群发送工单频道名称与直达链接。
- 通知记录会写入数据库去重，避免重复推送。

> [!WARNING]
> - 当 `BRIDGE_CATEGORIES` 与 `BRIDGE_NOTIFICATIONS` 的监听范围重叠时，同一 Forum 首帖可能会同时收到新帖摘要和正文转发。
> - Discord Bot 只能读取自身具备 **View Channel** 权限的频道和线程。

## 6. 部署与旧桥接切换提示

部署或更新前，先同步依赖并升级数据库：

```bash
uv sync
uv run nb orm upgrade
uv run nb run
```

如果你正在从独立的 `g0v0-bridge` 迁移到本机器人：

1. 切换已有路由前，请先停止独立的 `g0v0-bridge` 进程，避免两个实例重复转发同一批消息。
2. 旧独立桥接 SQLite 数据库中的消息映射与绑定记录不会自动导入，如需保留请单独迁移。
