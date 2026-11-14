# AGENTS.md

这是一个基于 **Agent Client Protocol (ACP)** Python SDK（`agent-client-protocol`）与多渠道接入 SDK（`lark-channel-sdk`、`dingtalk-channel-sdk`）构建的通用企业级 IM 智能助手/机器人 CLI 工具与 ACP 桥接网关（`channel-bot-cli-acp`）。

本项目的核心目标是：**通过即时通讯渠道（Channel）接收消息，并通过 ACP 协议转发给指定的外部 Agent 进行处理与流式回复；同时支持通过命令行直接向指定渠道主动发送消息与文件**。
- **服务监听模式 (`listen` / `serve`)**：启动时**必须提供**目标 ACP Agent 的启动命令，长连接监听渠道消息并通过 ACP 协议驱动 Agent 完成多轮交互与流式回显。
- **命令行主动发送模式 (`send`)**：仅用于向渠道会话发送消息或文件，启动时**无需提供** ACP Agent 启动命令。

---

## 1. 高层级架构设计 (High-Level Architecture)

### 1.1 系统全景架构图

```mermaid
flowchart TD
    subgraph IM_Channels["即时通讯平台 (IM Channels)"]
        User_Lark["飞书用户 (Feishu / Lark)"]
        User_DD["钉钉用户 (DingTalk)"]
    end

    subgraph Channel_Layer["通道接入与适配层 (Channel Abstraction Layer)"]
        Base_Channel["BaseBotChannel (通道抽象基类)\n- start_listening / close\n- send_message\n- 统一事件抽象与生命周期规范"]
        Feishu_Channel["FeishuBotChannel\n(基于 lark-channel-sdk)"]
        DingTalk_Channel["DingTalkBotChannel\n(基于 dingtalk-channel-sdk)"]
        Feishu_Channel -.->|继承/实现| Base_Channel
        DingTalk_Channel -.->|继承/实现| Base_Channel
    end

    subgraph Pipeline_Layer["管道与会话调度层 (Orchestration Layer)"]
        Msg_Norm["消息统一归一化\n- 文本清洗 / YAML Frontmatter 元数据注入\n- 多模态附件统一转 ACP ContentBlock (内存流转)"]
        Session_Mgr["会话管理器 (AgentSessionManager)\n- 基于 channel:chat_id 的互斥并发锁\n- 按会话维护 ACP Client 连接与 Session 生命周期"]
        Typing_Ind["交互状态反馈\n- 飞书 Reaction 状态表情 / 钉钉 Thinking 状态与骨架卡片"]
    end

    subgraph Agent_Core["ACP 协议桥接与智能体层 (ACP Client & Agent Runtime)"]
        ACP_Client["ACP Client 适配器 (基于 agent-client-protocol)\n- 按配置的启动命令拉起/连接目标 Agent 进程\n- initialize / new_session / prompt 生命周期管理\n- 接收 session_update 流式事件与权限/工具回调"]
        Ext_Agent["外部 ACP Agent 进程 (Stdio / Transport)\n- 如 Gemini CLI (gemini --acp)、Claude Code、自定义 ACP Agent"]
        ACP_Client <==>|JSON-RPC over Stdio| Ext_Agent
    end

    subgraph Stream_Response["统一流式/富媒体响应回显 (Streaming & Fallback)"]
        Stream_Router{"流式响应路由"}
        Card_Lark["飞书 CardKit 打字机流式卡片"]
        Card_DD["钉钉 AI Card 打字机流式卡片"]
        Fallback_MD["Markdown / 纯文本静态消息优雅降级"]
    end

    User_Lark <==>|WebSocket Stream| Feishu_Channel
    User_DD <==>|WebSocket Stream| DingTalk_Channel
    Base_Channel --> Msg_Norm
    Msg_Norm --> Session_Mgr
    Session_Mgr --> Typing_Ind
    Session_Mgr <==> ACP_Client
    ACP_Client ==> Stream_Router
    Stream_Router -->|Feishu| Card_Lark --> Feishu_Channel
    Stream_Router -->|DingTalk| Card_DD --> DingTalk_Channel
    Stream_Router -.->|异常/降级| Fallback_MD --> Base_Channel
```

### 1.2 核心分层设计

1. **通道抽象层 (Channel Layer)**
   - **统一接口规范**：通过 `BaseBotChannel` 定义标准的生命周期管理（`start_listening()`、`send_message()`、`close()`）与消息分发事件（`on_message()`）。
   - **双向长连接传输**：飞书与钉钉均基于官方/开源的 WebSocket Stream 协议，无需公网 IP、无须暴露 Webhook 端口，在内网服务器或本地环境均可实现双向双工通信。
   - **平台适配器**：
     - `FeishuBotChannel`：封装 `lark-channel-sdk`，管理飞书 WebSocket 客户端、CardKit 打字机流式卡片、表情状态章及富文本资源拉取。
     - `DingTalkBotChannel`：封装 `dingtalk-channel-sdk`，管理钉钉 Stream Client、AI 卡片打字机流式更新与降级机制。
     - **关于 `dingtalk_channel_sdk` 的内嵌说明**：由于钉钉官方迟迟未在 PyPI 发布正式版，项目当前直接将其源码复制置于 `src/dingtalk_channel_sdk` 下，并保持完全相同的顶层包导入名（`import dingtalk_channel_sdk`）。待官方正式版发布后，仅需更新 `pyproject.toml` 依赖并移除本地副本即可实现零代码改动的无缝切换。

2. **消息归一化与多模态适配层 (Normalization & Media Pipeline)**
   - **统一消息元数据协议**：将飞书与钉钉的异构消息格式归一化提取，并封装为 YAML Frontmatter 格式前置注入发往 Agent 的 Prompt 中，便于 Agent 清晰感知渠道平台、会话类型（单聊/群聊）、发送者与消息上下文：
     ```yaml
     ---
     channel: feishu | dingtalk
     chat_id: "..."
     sender_id: "..."
     message_id: "..."
     create_time: "..."
     chat_type: "p2p" | "group"
     ---
     ```
   - **多模态附件流式转置**：自动将接收到的图片、音频、文档及通用附件拉取至内存缓冲区，统一转化为 ACP 协议标准的 `ContentBlock`（如 `TextContentBlock`、`ImageContentBlock`、`AudioContentBlock`、`EmbeddedResourceContentBlock` 等）或降级描述文本，全程无磁盘临时文件残留，安全高效。

3. **会话编排与并发控制层 (Session & Concurrency Layer)**
   - **细粒度会话锁**：按照 `f"{channel}:{chat_id}"` 维护并发锁（`asyncio.Lock`），确保相同会话内的并发消息串行消费，彻底杜绝多消息并发造成的上下文污染与模型响应交错。
   - **即时思考反馈 (Typing Indicator)**：在 ACP Agent 推理与工具执行过程中，统一触发对端平台的状态感知反馈（如飞书状态表情章 `typing_reaction`，钉钉卡片 `mark_thinking` / `mark_done` 思考态），显著提升用户等待体验。

4. **ACP 协议桥接与智能体核心层 (ACP Client & Agent Runtime)**
   - 基于官方 `agent-client-protocol`（导入名 `acp`）SDK 实现标准 `acp.Client`。
   - **按需提供启动命令**：在服务监听模式（`listen` / `serve`）启动时，必须提供目标 ACP Agent 的启动命令（如通过 CLI 参数或环境变量指定可执行程序及参数），由 `AgentSessionManager` 按会话托管 ACP Agent 子进程（`spawn_agent_process` / `connect_to_agent`）与 ACP `session_id` 的生命周期（`initialize` -> `new_session` -> `prompt`）。
   - **流式事件桥接**：监听 ACP `session_update` 通知（如 `AgentMessageChunk`），实时汇聚并转化为异步流（`AsyncGenerator`），直接打通底层各平台的打字机卡片渲染链路；同时处理 Agent 发起的权限请求（`request_permission`）等客户端回调。

5. **统一应用与 CLI 入口层 (CLI & Runners)**
   - **命令行模式 (`send`)**：支持按指定渠道（`--channel feishu/dingtalk`）向目标会话主动投递文本、Markdown、多图及混合附件。**在此模式下无需提供 ACP 启动命令**，不启动也不连接任何 Agent 进程。
   - **服务监听网关模式 (`listen` / `serve`)**：支持启动单一通道（`feishu` / `dingtalk`）或同时启动飞书和钉钉双通道（`all`）长连接，作为跨平台统一 ACP 机器人网关。**在此模式下启动时必须提供 ACP 启动命令**。

---

## 2. 核心功能

### 命令行主动发送模式 (CLI Send Mode)
- 用户（或 Agent 通过 Skill 调用）可通过命令行指定平台与目标会话，主动发送文本、Markdown、图片以及本地附件文件，支持标准输入管道（`stdin`）与多文件混合发送。
- 仅校验目标 IM 渠道凭据，**不需要配置或提供 ACP Agent 启动命令**。

### 服务监听网关模式 (Service Listen Mode)
- 启动时接收用户提供的 ACP Agent 启动命令，建立飞书/钉钉长连接监听入站事件；
- 收到消息后拉取多模态数据至内存，组装 YAML Frontmatter 与 ACP `ContentBlock` 列表，通过 ACP 协议转发给指定的 Agent；
- 优先通过各平台的打字机卡片（Feishu CardKit / DingTalk AI Card）流式打字回显 ACP `AgentMessageChunk`，在卡片不支持或限流时自动平滑降级为静态 Markdown / 纯文本。

---

## 3. 开发工具与环境规范

- **Python 版本**：`>= 3.14`
- **包管理工具**：严格使用 `uv` 进行依赖管理与环境执行。
- **自动化测试**：`uv run pytest` 执行单元测试与集成测试。
- **代码规范检查**：`uv run ruff check` 与 `uv run ruff format`。

---

## 4. 编码规范

- **导入风格**：
  - 核心包内部模块间引用（`src/channel_bot_cli_acp` 内部各模块及 `__init__.py`）统一使用**显式相对导入**（如 `from .config import Config`、`from .channels.base import BaseBotChannel`、`from .utils import create_media_from_bytes`），严禁在包内使用绝对导入自身包名。
  - 钉钉 SDK 引用统一使用标准顶层包名 `from dingtalk_channel_sdk import ...`（对应 `src/dingtalk_channel_sdk`），不得使用跨目录相对导入，以便未来官方 PyPI 包发布后无缝切换。
- **适配器与协议解耦规范**：
  - 各具体渠道的 SDK 依赖（`lark_channel`、`dingtalk_channel_sdk`）严格隔离在 `channels/` 对应的实现中，不得侵入 `agent.py` 或公共业务层。
  - ACP 协议客户端逻辑（`acp` SDK）严格收敛在 `agent.py` 与多模态转换工具中，通道层仅面向统一的会话管理器接口编程。
  - `send` 子命令路径不得强依赖或触发 ACP Agent 启动命令校验，确保纯消息发送场景轻量独立。
- **健壮性与优雅降级**：所有外部网络 I/O、资源下载、ACP 子进程通信、流式卡片更新均须包裹完善的错误处理、超时控制与保底降级逻辑，保证服务常驻不中断。

---

## 5. 目录结构

```text
channel-bot-cli-acp/
├── pyproject.toml                         # 项目元数据与依赖配置
├── README.md                              # 项目使用说明
├── AGENTS.md                              # Agent 与高层级架构设计规范
├── src/
│   ├── channel_bot_cli_acp/               # 核心源码包
│   │   ├── __init__.py                    # 包导出与版本定义
│   │   ├── cli.py                         # CLI 命令行入口与服务启动调度 (listen / send / version)
│   │   ├── config.py                      # 统一多渠道与 ACP 启动配置模型 (Feishu / DingTalk / ACP)
│   │   ├── agent.py                       # ACP Client 会话管理器、进程托管与多轮流式交互
│   │   ├── utils.py                       # 多模态媒体转换 (ACP ContentBlock) 与公共辅助工具
│   │   └── channels/                      # 通道抽象与各平台适配层
│   │       ├── __init__.py                # 通道工厂与对外导出
│   │       ├── base.py                    # 通用通道基类 (BaseBotChannel) 与统一消息类型
│   │       ├── feishu.py                  # 飞书通道适配器 (基于 lark-channel-sdk)
│   │       └── dingtalk.py                # 钉钉通道适配器 (基于 dingtalk-channel-sdk)
│   └── dingtalk_channel_sdk/              # 钉钉 Channel SDK 本地源码副本 (待官方发版后无缝切换)
├── tests/                                 # 测试目录
│   └── test_*.py                          # 单元测试用例
└── skills/                                # 配套 Skill 文档与能力扩展
```
