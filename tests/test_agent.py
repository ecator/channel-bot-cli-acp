"""ACP 客户端与会话管理器单元测试（含真实 stdio 子进程集成测试）。"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest
from acp.schema import (
    PermissionOption,
    ToolCallUpdate,
)

from channel_bot_cli_acp.agent import (
    AcpBridgeClient,
    AgentSessionManager,
    parse_acp_command,
)


def test_parse_acp_command(tmp_path: Path) -> None:
    prog, args = parse_acp_command("gemini --acp --model gemini-2.5-flash")
    assert args == ["--acp", "--model", "gemini-2.5-flash"]
    assert "gemini" in prog.lower()

    script = tmp_path / "dummy_agent.py"
    script.write_text("print('hi')\n", encoding="utf-8")
    prog_py, args_py = parse_acp_command([str(script), "--flag"])
    assert prog_py == sys.executable
    assert args_py == [str(script), "--flag"]

    with pytest.raises(ValueError, match="不能为空"):
        parse_acp_command("   ")


async def test_acp_bridge_client_fs_and_terminal_callbacks(tmp_path: Path) -> None:
    client = AcpBridgeClient(work_dir=tmp_path, auto_approve=True)

    # 1. 权限自动审批
    perm_resp = await client.request_permission(
        session_id="s1",
        tool_call=ToolCallUpdate(tool_call_id="tc1", title="run command"),
        options=[
            PermissionOption(option_id="opt_allow", name="Allow", kind="allow_once"),
            PermissionOption(option_id="opt_deny", name="Deny", kind="reject_once"),
        ],
    )
    assert perm_resp.outcome.outcome == "selected"
    assert perm_resp.outcome.option_id == "opt_allow"

    # 2. 文件读写回调
    await client.write_text_file("s1", "notes/hello.txt", "line1\nline2\nline3")
    read_resp = await client.read_text_file("s1", "notes/hello.txt", line=2, limit=1)
    assert read_resp.content == "line2"

    # 3. 终端执行回调
    term_resp = await client.create_terminal(
        session_id="s1",
        command=sys.executable,
        args=["-c", "print('terminal-ok')"],
    )
    exit_resp = await client.wait_for_terminal_exit("s1", term_resp.terminal_id)
    assert exit_resp.exit_code == 0
    out_resp = await client.terminal_output("s1", term_resp.terminal_id)
    assert "terminal-ok" in out_resp.output
    await client.release_terminal("s1", term_resp.terminal_id)


async def test_agent_session_manager_real_acp_subprocess(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """使用真实的 ACP Agent 子进程测试 initialize -> new_session -> prompt -> session_update 全链路。"""
    agent_script = tmp_path / "mock_acp_agent.py"
    agent_script.write_text(
        """
import asyncio
from typing import Any
from uuid import uuid4
from acp import (
    Agent,
    InitializeResponse,
    NewSessionResponse,
    PromptResponse,
    SetSessionConfigOptionResponse,
    run_agent,
)
from acp.interfaces import Client
from acp.schema import (
    AgentMessageChunk,
    ClientCapabilities,
    Implementation,
    SessionConfigOptionSelect,
    SessionConfigSelectOption,
    TextContentBlock,
)

class EchoStreamAgent(Agent):
    _conn: Client
    current_model: str = "gemini-2.5-flash"

    def on_connect(self, conn: Client) -> None:
        self._conn = conn

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: ClientCapabilities | None = None,
        client_info: Implementation | None = None,
        **kwargs: Any,
    ) -> InitializeResponse:
        return InitializeResponse(protocol_version=protocol_version)

    async def new_session(self, cwd: str, **kwargs: Any) -> NewSessionResponse:
        return NewSessionResponse(
            session_id=f"sess-{uuid4().hex[:8]}",
            config_options=[
                SessionConfigOptionSelect(
                    id="model",
                    name="Model",
                    category="model",
                    current_value=self.current_model,
                    options=[
                        SessionConfigSelectOption(
                            value="gemini-2.5-flash",
                            name="Gemini 2.5 Flash",
                        ),
                        SessionConfigSelectOption(
                            value="gemini-3.8-flash",
                            name="Gemini 3.8 Flash",
                        ),
                    ],
                )
            ],
        )

    async def set_config_option(
        self, config_id: str, session_id: str, value: str | bool, **kwargs: Any
    ) -> SetSessionConfigOptionResponse:
        if config_id == "model" and isinstance(value, str):
            self.current_model = value
        return SetSessionConfigOptionResponse(config_options=[])

    async def prompt(self, session_id: str, prompt: list[Any], **kwargs: Any) -> PromptResponse:
        texts = [getattr(b, "text", "") for b in prompt if hasattr(b, "text")]
        combined = " | ".join(texts)
        for part in [f"[Model:{self.current_model}] ", f"Echo: {combined}", " [Chunk2]"]:
            await self._conn.session_update(
                session_id=session_id,
                update=AgentMessageChunk(content=TextContentBlock(text=part)),
            )
        return PromptResponse(stop_reason="end_turn")

if __name__ == "__main__":
    asyncio.run(run_agent(EchoStreamAgent()))
""".strip(),
        encoding="utf-8",
    )

    caplog.set_level(logging.DEBUG, logger="channel_bot_cli_acp.agent")
    manager = AgentSessionManager(
        acp_command=[sys.executable, str(agent_script)],
        acp_model="gemini-3.8-flash",
        work_dir=tmp_path,
    )
    try:
        agent = await manager.get_or_create_agent("feishu:oc_test")
        assert any(
            "ACP Session config_options" in record.message
            and "gemini-2.5-flash" in record.message
            for record in caplog.records
        )
        response = await agent.chat(["---frontmatter---", "Hello ACP!"])

        chunks: list[str] = []
        async for token in response:
            chunks.append(token)

        full_text = "".join(chunks)
        assert (
            "[Model:gemini-3.8-flash] Echo: ---frontmatter--- | Hello ACP! [Chunk2]"
            == full_text
        )
        # 二次调用 response.text() 仍可拿到完整内容（用于卡片流式降级）
        assert await response.text() == full_text
    finally:
        await manager.close_all()


async def test_agent_session_manager_without_acp_command_raises_on_session_create() -> (
    None
):
    # 初始化时不报错（保证 send 模式不提供 acp_command 时可正常实例化通道）
    manager = AgentSessionManager(acp_command=None)
    with pytest.raises(ValueError, match="未配置 ACP Agent 启动命令"):
        await manager.get_or_create_agent("dingtalk:cid_123")


async def test_acp_model_skipped_when_server_does_not_support_model_option(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """当服务端未在 config_options 中返回 model 配置项时，设置 acp_model 应被自动忽略而不报错。"""
    agent_script = tmp_path / "no_model_opt_agent.py"
    agent_script.write_text(
        """
import asyncio
from typing import Any
from acp import Agent, InitializeResponse, NewSessionResponse, PromptResponse, run_agent
from acp.interfaces import Client
from acp.schema import AgentMessageChunk, ClientCapabilities, Implementation, TextContentBlock

class MinimalAgent(Agent):
    _conn: Client

    def on_connect(self, conn: Client) -> None:
        self._conn = conn

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: ClientCapabilities | None = None,
        client_info: Implementation | None = None,
        **kwargs: Any,
    ) -> InitializeResponse:
        return InitializeResponse(protocol_version=protocol_version)

    async def new_session(self, cwd: str, **kwargs: Any) -> NewSessionResponse:
        return NewSessionResponse(session_id="sess-minimal", config_options=None)

    async def prompt(self, session_id: str, prompt: list[Any], **kwargs: Any) -> PromptResponse:
        await self._conn.session_update(
            session_id=session_id,
            update=AgentMessageChunk(content=TextContentBlock(text="ok-without-model")),
        )
        return PromptResponse(stop_reason="end_turn")

if __name__ == "__main__":
    asyncio.run(run_agent(MinimalAgent()))
""".strip(),
        encoding="utf-8",
    )

    caplog.set_level(logging.INFO, logger="channel_bot_cli_acp.agent")
    manager = AgentSessionManager(
        acp_command=[sys.executable, str(agent_script)],
        acp_model="claude-sonnet-5-5",
        work_dir=tmp_path,
    )
    try:
        agent = await manager.get_or_create_agent("dingtalk:cid_no_model")
        resp = await agent.chat("ping")
        assert await resp.text() == "ok-without-model"
        assert any("不支持模型配置" in record.message for record in caplog.records)
    finally:
        await manager.close_all()
