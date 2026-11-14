# Channel Bot CLI ACP

[![Python Version](https://img.shields.io/badge/python->=3.14-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![ACP](https://img.shields.io/badge/Powered%20by-Agent%20Client%20Protocol-orange.svg)](https://github.com/agentclientprotocol/python-sdk)
[![Channels](https://img.shields.io/badge/IM%20Channels-Feishu%20%7C%20DingTalk-brightgreen.svg)](#)

通用企业级多渠道（**飞书 Feishu / Lark** & **钉钉 DingTalk**）即时通讯 AI 智能助手、命令行工具与双工长连接 ACP 桥接网关。

基于 **Agent Client Protocol (`agent-client-protocol`)**、**`lark-channel-sdk`** 与 **`dingtalk-channel-sdk`** 深度构建，支持双工 WebSocket Stream 长连接监听、AI 卡片打字机流式输出、主动消息/多媒体附件投递，以及细粒度会话并发隔离与零磁盘内存多模态流转。

---

## 核心特性

- 🔌 **标准 ACP 协议桥接 (Agent Client Protocol)**：
  - **服务监听模式 (`listen` / `serve`)**：启动时提供目标 ACP Agent 的启动命令（`--acp-command` 或 `ACP_COMMAND`），通过标准 JSON-RPC over Stdio 驱动任意兼容 ACP 协议的外部 Agent（如 `gemini --acp`、Claude Code、自定义 ACP Agent 等）。
  - **命令行主动发送模式 (`send`)**：直接向指定渠道会话发送文本、Markdown 或本地文件附件，**启动时无需提供 ACP Agent 启动命令**。
- 🌐 **双平台全特性适配 (Feishu & DingTalk)**：
  - **飞书**：支持 WebSocket 长连接、CardKit 流式打字机卡片、Reaction 思考中表情反馈与多媒体附件直传。
  - **钉钉**：支持 Stream 模式双向长连接、AI 卡片流式打字机、思考/完成状态流转卡片与主动单聊/群聊推送（内置 `dingtalk_channel_sdk` 源码副本，待官方正式发版后可无缝切换）。
- 🔄 **双通道并发监听 (`--channel all`)**：
  - 支持单进程内同时建立飞书与钉钉的双工长连接，共享相同的会话调度器与 ACP Agent 会话管理，充当全企业统一的跨平台 AI 机器人网关。
- 🔀 **3 级流式回显与平滑降级机制 (3-Tier Streaming & Fallback)**：
  1. **第一级 (卡片打字机)**：优先使用飞书 CardKit 或钉钉 AI Card 打字机实时动态流式回显 ACP `AgentMessageChunk`；
  2. **第二级 (标准 Markdown)**：若平台卡片未授权或创建失败，无缝降级为标准 Markdown 富文本消息回复；
  3. **第三级 (纯文本)**：若富文本解析受限，保底降级为纯文本 (Plain Text) 发送，确保对话链路 100% 高可用。
- 🔒 **细粒度会话并发隔离 (`channel:chat_id` Locks)**：
  - 每个会话维护独立的并发互斥锁（`asyncio.Lock`），实现同一群聊/私聊内的并发消息排队串行消费，彻底杜绝上下文污染与回复穿插。
  - 不同群聊与平台之间全异步并发执行，互不阻塞。
- 💾 **零磁盘内存多模态管道 (Zero-Disk In-Memory Media Pipeline)**：
  - 接收到的用户图片、音频、PDF、代码等文件全部拉取至内存缓冲区，通过 `create_media_from_bytes` 统一转化为 ACP 标准 `ContentBlock`（`ImageContentBlock`、`AudioContentBlock`、`EmbeddedResourceContentBlock` 等），全程无磁盘临时文件残留。
- 📋 **统一 YAML Frontmatter 消息归一化**：
  - 异构平台的事件消息清洗归一化，自动为 Agent 注入清晰的会话上下文元数据：
    ```yaml
    ---
    channel: feishu | dingtalk
    chat_id: "..."
    sender_id: "..."
    message_id: "..."
    create_time: "..." # ISO 8601
    chat_type: "p2p" | "group"
    ---
    ```
- 🖥️ **跨平台管道与编码保护 (Windows UTF-8 Safe)**：
  - 完美支持标准输入 (`stdin`) 管道输入，内置强鲁棒性的 UTF-8 / UTF-8-SIG 解码与回退机制，彻底避免 Windows 终端下的代码页乱码问题。

---

## 环境配置

在项目根目录或指定的工作目录下创建 `.env` 文件进行配置：

### 环境变量一览表

| 环境变量名 | 所属模块 / 渠道 | 必填项 | 默认值 | 说明与示例 |
|---|---|---|---|---|
| `DD_CLIENT_ID` | 钉钉 (DingTalk) | 是 (使用钉钉时) | 无 | 钉钉企业内部应用 AppKey (即 Client ID) |
| `DD_CLIENT_SECRET` | 钉钉 (DingTalk) | 是 (使用钉钉时) | 无 | 钉钉企业内部应用 AppSecret (即 Client Secret) |
| `FEISHU_APP_ID` | 飞书 (Feishu) | 是 (使用飞书时) | 无 | 飞书企业自建应用 App ID（向后兼容 `LARK_APP_ID`） |
| `FEISHU_APP_SECRET` | 飞书 (Feishu) | 是 (使用飞书时) | 无 | 飞书企业自建应用 App Secret（向后兼容 `LARK_APP_SECRET`） |
| `FEISHU_DOMAIN` | 飞书 (Feishu) | 否 | `open.feishu.cn` | 开放平台接口域名（向后兼容 `LARK_DOMAIN`） |
| `ACP_COMMAND` | ACP 智能体 | 是 (`listen` 模式未传 `--acp-command` 时) | 无 | 目标 ACP Agent 启动命令（如 `gemini --acp`；`send` 模式无需提供） |
| `ACP_MODEL` | ACP 智能体 | 否 | 服务端默认 | 可选。ACP Session 模型名称（如 `gemini-3.8-flash`；若服务端不支持则自动忽略） |
| `LOG_LEVEL` | 系统全局 | 否 | `INFO` | 日志输出级别：`DEBUG`, `INFO`, `WARNING`, `ERROR` |

### 完整的 `.env` 配置范例

```env
# ==========================================
# 1. 钉钉凭据 (DingTalk Credentials)
# ==========================================
DD_CLIENT_ID=dingxxxxxxxxxxxx
DD_CLIENT_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx

# ==========================================
# 2. 飞书凭据 (Feishu Credentials)
# ==========================================
FEISHU_APP_ID=cli_xxxxxxxxxxxxxx
FEISHU_APP_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
# FEISHU_DOMAIN=https://open.feishu.cn

# ==========================================
# 3. ACP Agent 启动配置 (仅 listen 模式需要)
# ==========================================
ACP_COMMAND="gemini --acp"
# ACP_MODEL=gemini-3.8-flash

# ==========================================
# 4. 全局日志输出级别
# ==========================================
LOG_LEVEL=INFO
```

---

## 快速开始

推荐直接使用 `uvx` 免安装运行（需安装 [uv](https://github.com/astral-sh/uv)）：

```bash
# 查看帮助文档
uvx channel-bot-cli-acp --help

# 启动双通道并发监听并指定 ACP Agent 启动命令
uvx channel-bot-cli-acp listen --channel all --acp-command "gemini --acp"

# 命令行主动发送一条通知 (无需提供 --acp-command)
uvx channel-bot-cli-acp send --chat-id <目标会话ID> -m "Hello from channel-bot-cli-acp!"
```

若在本地克隆代码开发：

```bash
# 安装依赖
uv sync

# 运行长连接服务
uv run channel-bot-cli-acp listen --acp-command "gemini --acp"

# 执行测试用例
uv run pytest
```

---

## CLI 命令行使用指南

### 全局参数（置于子命令之前）

| 参数 | 缩写 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `--work-dir` | `-w` | 否 | 当前路径 | 指定工作目录，自动加载该目录下的 `.env`，并作为 ACP Agent 会话的工作目录 (`cwd`) |
| `--log-level` | 无 | 否 | `INFO` | 设置日志输出级别：`DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `--acp-command` | `-a` | `listen` 必填 | `ACP_COMMAND` | 目标 ACP Agent 启动命令（也可置于 `listen` 子命令之后；`send` 模式无需提供） |
| `--acp-model` | 无 | 否 | `ACP_MODEL` | 可选。指定 ACP Session 模型名称（若服务端不支持则自动忽略） |

---

### 1. 长连接服务监听 (`listen` / `serve`)

启动常驻 WebSocket Stream 长连接网关，实时接收消息、下载内存多模态附件并通过 ACP 协议转发给指定的外部 Agent 进行多轮思考与流式卡片回复。

```bash
uvx channel-bot-cli-acp listen --acp-command "gemini --acp" [选项]
# 或使用等价别名
uvx channel-bot-cli-acp serve --acp-command "gemini --acp" [选项]
```

#### 选项说明

- `--acp-command`, `--agent-command`, `-a <COMMAND>`：**必填**（若未在环境变量 `ACP_COMMAND` 中配置）。指定目标 ACP Agent 的启动命令。
- `--acp-model <MODEL>`：可选。指定 ACP Session 使用的模型（如 `gemini-3.8-flash`；若服务端 `config_options` 不支持 `model` 配置项则自动忽略）。
- `--channel {dingtalk,feishu,all}`：指定监听通道。
  - `all`：**双通道并发监听模式**。同时启动飞书和钉钉长连接，共享相同的会话管理器与 ACP 会话。
  - `dingtalk`：仅监听钉钉通道。
  - `feishu`：仅监听飞书通道。
  - *未指定时*：按环境变量配置自动推断（优先钉钉，若仅有飞书凭据则推断为飞书）。
- `--chat-id`, `-c <CHAT_ID>`：可选过滤参数。指定后仅响应该会话的消息，其他会话消息自动忽略。

---

### 2. 命令行主动发送消息 (`send`)

支持向指定的群聊或单聊会话主动推送富文本 Markdown、纯文本、本地多文件附件或通过管道输入构建输出与监控日志。**此模式下无需提供 ACP 启动命令**。

```bash
uvx channel-bot-cli-acp send --chat-id <目标会话ID> [选项]
```

#### 选项说明

- `--chat-id`, `-c <CHAT_ID>`：**必填**。目标会话 ID：
  - **飞书**：群聊 ID 以 `oc_...` 开头，单聊用户 ID 以 `ou_...` 开头；
  - **钉钉**：群聊会话 ID 以 `cid...` 开头（即 openConversationId），单聊用户 ID 使用员工 `userId`。
- `--channel {dingtalk,feishu}`：目标渠道。未指定时根据环境变量自动推断（钉钉优先）。
- `--message`, `-m <TEXT>`：要发送的文本/Markdown 内容。若指定为 `-`，表示从标准输入读取。
- `--stdin`, `-s`：指示从标准输入读取内容（与 `-m` 互斥）。
- `--file`, `-f <PATHS...>`：待发送的本地文件路径，支持同时指定多个文件（空格分隔）。
- `--type`, `-t {markdown,text}`：消息格式，默认为 `markdown`。

---

### 3. 版本信息查询 (`version`)

```bash
# 查看标准版本信息
uvx channel-bot-cli-acp version

# 仅输出版本号 (适合脚本解析)
uvx channel-bot-cli-acp version --short
```

---

## 工程规范与测试

```bash
# 1. 运行自动化测试套件
uv run pytest

# 2. 代码静态规范检查
uv run ruff check

# 3. 代码格式化校验
uv run ruff format --check
```

---

## 许可证

本项目基于 [MIT 许可证](LICENSE) 开源。
