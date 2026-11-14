---
name: channel-bot-cli-acp
description: Comprehensive multi-channel IM bot CLI & ACP service gateway (Feishu & DingTalk). 指导如何在命令行或脚本中使用 channel-bot-cli-acp 向钉钉 (DingTalk) 与飞书 (Feishu) 主动发送文本、Markdown、单/多文件附件及管道输入，以及启动双通道双工长连接 ACP 监听网关。
metadata:
  author: Martin
---

# Channel Bot CLI ACP 技能手册

`channel-bot-cli-acp` 是一个基于 Agent Client Protocol (`agent-client-protocol`) 与企业级即时通讯平台（飞书 Feishu / 钉钉 DingTalk）构建的通用 IM 智能助手与 ACP 桥接网关。本手册为智能体与开发者提供完整的命令行操作、参数规范、工作流集成与实战示例。

---

## 1. 智能体行动指南 (Agent Action Guide)

当作为自主智能体（Autonomous Agent）使用本技能时，请遵循以下核心原则：

1. **主动发送为主 (`send`)**：
   - 在自动化运维、开发报告推送、CI/CD 通知、测试结果反馈及告警场景中，**仅需调用 `send` 命令**。
   - **`send` 模式无需提供 ACP 启动命令**（`--acp-command`）。
   - **严禁擅自启动 `listen`**，除非用户明确要求“启动后台监听服务”、“运行机器人网关”或“作为长连接 Daemon 运行”。
2. **确定目标渠道 (`--channel`)**：
   - 钉钉渠道：显式指定 `--channel dingtalk`。
   - 飞书渠道：显式指定 `--channel feishu`。
   - 若用户未指定渠道且会话 ID 无明显特征，CLI 会根据环境变量自动推断（优先检测钉钉凭据 `DD_CLIENT_ID`，其次检测飞书凭据 `FEISHU_APP_ID`）。
3. **获取会话标识 (`--chat-id` / `-c`)**：
   - `chat_id` 为发送消息的必填参数。若用户提示词中未提供，**必须主动引导用户提供目标 `chat_id`**。
   - **飞书 (Feishu)**：
     - 群聊 ID 通常以 `oc_` 开头（如 `oc_a1b2c3d4e5f6...`）。
     - 用户私聊 ID 通常为 `ou_...` 或用户 open_id。
   - **钉钉 (DingTalk)**：
     - 群聊 ID 通常以 `cid` 或 `chat` 开头（如 `cid123456...` 或 `chatxxxxxxxx`，即 openConversationId）。
     - 用户私聊 ID 通常为员工的 `staff_id` 或 `userId`（如 `012345678`）。
   - 允许携带渠道前缀（如 `feishu:oc_xxx` 或 `dingtalk:cid_xxx`），系统内部会自动剥离统一处理。
4. **格式与多模态文件处理**：
   - 默认推荐使用 Markdown 格式（`--type markdown`），支持排版标题、加粗、表格、代码块与链接。
   - 发送程序日志、长文本或构建输出时，优先采用管道标准输入（`--stdin` 或 `-m -`）。
   - 发送本地图片或报告附件时，使用 `--file` / `-f`（支持多文件混合投递）。

---

## 2. 凭据与环境配置

在执行命令所在路径或指定的工作目录（`--work-dir`）下配置 `.env` 文件：

```env
# ==========================================
# 钉钉凭据 (DingTalk Credentials)
# ==========================================
DD_CLIENT_ID=dingxxxxxxxxxxxxxx
DD_CLIENT_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx

# ==========================================
# 飞书凭据 (Feishu Credentials)
# ==========================================
FEISHU_APP_ID=cli_xxxxxxxxxxxxxx
FEISHU_APP_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
# 兼容历史变量名: LARK_APP_ID / LARK_APP_SECRET
# FEISHU_DOMAIN=https://open.feishu.cn

# ==========================================
# ACP Agent 启动命令 (仅 listen 模式需要，send 模式无需配置)
# ==========================================
ACP_COMMAND="gemini --acp"
# 可选：指定 ACP 模型 (若服务端不支持则自动忽略)
# ACP_MODEL=gemini-3.8-flash
LOG_LEVEL=INFO
```

---

## 3. CLI 命令完整参数规范

### 3.1 全局参数（置于子命令前）

| 参数 | 缩写 | 必填 | 默认值 | 详细说明 |
|---|---|---|---|---|
| `--work-dir` | `-w` | 否 | 当前终端工作目录 | 指定工作目录路径。系统优先加载该目录下的 `.env`；在 `listen` 模式下还会作为 ACP Agent 的工作目录 (`cwd`) |
| `--log-level` | 无 | 否 | `INFO` | 设置控制台日志输出级别：`DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `--acp-command` | `-a` | `listen` 必填 | `ACP_COMMAND` | 目标 ACP Agent 启动命令（`send` 模式无需提供） |

---

### 3.2 `send` 子命令：主动发送消息与文件（无需 ACP 启动命令）

```bash
uvx channel-bot-cli-acp send --chat-id <ID> [选项]
```

| 参数 | 缩写 | 必填 | 默认值 | 详细说明 |
|---|---|---|---|---|
| `--chat-id` | `-c` | **是** | 无 | 目标会话 ID。飞书群聊 (`oc_...`) / 飞书用户 (`ou_...`)；钉钉群聊 (`cid...`) / 钉钉用户 (`userId`) |
| `--channel` | 无 | 否 | 自动推断 | 目标 IM 平台：`dingtalk`（钉钉）或 `feishu`（飞书） |
| `--message` | `-m` | 否 | `None` | 要发送的消息文本或 Markdown。若指定为 `-`，表示从标准输入 (stdin) 读取 |
| `--stdin` | `-s` | 否 | `False` | 显式指示从标准输入读取消息内容（与 `--message` 互斥） |
| `--file` | `-f` | 否 | `None` | 要发送的本地文件路径，支持同时传入多个路径（空格分隔） |
| `--type` | `-t` | 否 | `markdown` | 消息格式类型：`markdown`（默认推荐）或 `text`（纯文本） |

---

### 3.3 `listen` (别名 `serve`) 子命令：双工长连接 ACP 网关

启动 WebSocket / Stream 长连接，常驻监听群聊与私聊消息，并通过 ACP 协议转发给指定的外部 Agent 处理与流式回复。

```bash
uvx channel-bot-cli-acp listen --acp-command "gemini --acp" [选项]
```

| 参数 | 缩写 | 必填 | 默认值 | 详细说明 |
|---|---|---|---|---|
| `--acp-command` | `-a` | **是** (或配置 `ACP_COMMAND`) | `ACP_COMMAND` | 目标 ACP Agent 启动命令（如 `"gemini --acp"`） |
| `--acp-model` | 无 | 否 | `ACP_MODEL` | 可选。指定 ACP Session 模型名称（若服务端不支持则自动忽略） |
| `--channel` | 无 | 否 | 自动推断 | 监听渠道：`dingtalk`（仅钉钉）、`feishu`（仅飞书）或 `all`（同时监听飞书与钉钉双通道） |
| `--chat-id` | `-c` | 否 | `None` | 可选的会话过滤白名单。若指定，则仅响应该会话的消息 |

---

### 3.4 `version` 子命令：查看版本信息

```bash
uvx channel-bot-cli-acp version
uvx channel-bot-cli-acp version --short
```
