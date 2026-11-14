"""ACP (Agent Client Protocol) 客户端、会话与子进程交互管理模块。"""

from __future__ import annotations

import asyncio
import asyncio.subprocess as aio_subprocess
import contextlib
import logging
import os
import shlex
import shutil
import sys
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self
from uuid import uuid4

from acp import (
    PROTOCOL_VERSION,
    Agent,
    Client,
    ConnectMcpResponse,
    DisconnectMcpResponse,
    RequestError,
    spawn_agent_process,
)
from acp.core import ClientSideConnection
from acp.schema import (
    AgentMessageChunk,
    AllowedOutcome,
    ClientCapabilities,
    CreateElicitationResponse,
    CreateTerminalResponse,
    DeclineElicitationResponse,
    DeniedOutcome,
    ElicitationMode,
    EmbeddedResourceContentBlock,
    EnvVariable,
    FileSystemCapabilities,
    Implementation,
    KillTerminalResponse,
    PermissionOption,
    ReadTextFileResponse,
    ReleaseTerminalResponse,
    RequestPermissionResponse,
    ResourceContentBlock,
    TerminalExitStatus,
    TerminalOutputResponse,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
    WaitForTerminalExitResponse,
    WriteTextFileResponse,
)

from .utils import normalize_prompt_blocks

logger = logging.getLogger(__name__)


def parse_acp_command(acp_command: str | Sequence[str]) -> tuple[str, list[str]]:
    """解析 ACP Agent 启动命令字符串或参数序列为 (executable, args)。

    支持 Windows 与 POSIX 路径及引号解析，自动通过 shutil.which 解析可执行文件路径，
    若目标是 .py 脚本文件则自动使用当前 Python 解释器启动。

    Args:
        acp_command: 启动命令字符串（如 "gemini --acp"）或参数列表。

    Returns:
        (executable, args) 元组。

    Raises:
        ValueError: 当启动命令为空或无法解析出有效程序名时抛出。
        TypeError: 当传入参数类型不受支持时抛出。
    """
    if isinstance(acp_command, str):
        raw = acp_command.strip()
        if not raw:
            raise ValueError("ACP Agent 启动命令不能为空")
        tokens = shlex.split(raw, posix=(os.name != "nt"))
        if os.name == "nt":
            tokens = [
                t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "'") else t
                for t in tokens
            ]
    elif isinstance(acp_command, Sequence):
        tokens = [str(item).strip() for item in acp_command if str(item).strip()]
    else:
        raise TypeError(f"不支持的 ACP 启动命令类型: {type(acp_command)!r}")

    if not tokens:
        raise ValueError("ACP Agent 启动命令不能为空")

    program = tokens[0]
    args = list(tokens[1:])

    program_path = Path(program)
    if program.lower().endswith(".py") and program_path.is_file():
        return sys.executable, [str(program_path), *args]

    resolved = shutil.which(program)
    if resolved:
        program = resolved

    return program, args


def _pick_preferred_option(
    options: Iterable[PermissionOption],
) -> PermissionOption | None:
    """在非交互式 IM 机器人场景中自动挑选允许执行的权限选项。"""
    best: PermissionOption | None = None
    for option in options:
        if getattr(option, "kind", None) in {"allow_always", "allow_once"}:
            return option
        best = best or option
    return best


def _slice_text(content: str, line: int | None, limit: int | None) -> str:
    """按行号 (1-based) 与行数上限裁剪文件内容。"""
    lines = content.splitlines()
    start = max(line - 1, 0) if line else 0
    end = min(start + limit, len(lines)) if limit else len(lines)
    return "\n".join(lines[start:end])


def _extract_chunk_text(content: Any) -> str:
    """从 ACP AgentMessageChunk.content 中提取文本内容。"""
    if isinstance(content, TextContentBlock):
        return content.text
    if isinstance(content, EmbeddedResourceContentBlock):
        resource = content.resource
        text = getattr(resource, "text", None)
        return text if isinstance(text, str) else ""
    if isinstance(content, ResourceContentBlock):
        return content.name or content.uri or ""
    if isinstance(content, dict):
        text = content.get("text")
        return text if isinstance(text, str) else ""
    return ""


@dataclass
class _ManagedTerminal:
    """ACP Client 端托管的子进程终端状态。"""

    process: aio_subprocess.Process
    output_byte_limit: int = 1024 * 1024
    buffer: bytearray = field(default_factory=bytearray)
    truncated: bool = False
    reader_task: asyncio.Task[None] | None = None


class AcpBridgeClient(Client):
    """桥接即时通讯渠道与外部 ACP Agent 的客户端实现。"""

    def __init__(
        self,
        work_dir: str | Path | None = None,
        auto_approve: bool = True,
    ) -> None:
        self.work_dir = Path(work_dir).resolve() if work_dir else Path.cwd().resolve()
        self.auto_approve = auto_approve
        self._turn_queues: dict[str, asyncio.Queue[str | None]] = {}
        self._default_queue: asyncio.Queue[str | None] | None = None
        self._terminals: dict[str, _ManagedTerminal] = {}
        self._agent_conn: Agent | None = None

    def on_connect(self, conn: Agent) -> None:
        """当与对端 ACP Agent 建立连接时保存引用。"""
        self._agent_conn = conn

    async def connect_mcp(self, server_id: str, **kwargs: Any) -> ConnectMcpResponse:
        """处理 ACP Agent 发起的客户端托管 MCP 连接请求。"""
        raise RequestError.method_not_found("mcp/connect")

    async def disconnect_mcp(
        self, connection_id: str, **kwargs: Any
    ) -> DisconnectMcpResponse:
        """处理 ACP Agent 发起的客户端托管 MCP 断开请求。"""
        raise RequestError.method_not_found("mcp/disconnect")

    async def mcp_message(
        self,
        connection_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        """处理 ACP Agent 发起的客户端托管 MCP 消息请求。"""
        raise RequestError.method_not_found("mcp/message")

    async def notify_mcp(
        self,
        connection_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """处理 ACP Agent 发送的客户端托管 MCP 通知。"""
        logger.debug("忽略未启用的 ACP MCP 通知: %s (%s)", method, connection_id)

    def register_turn_queue(
        self, session_id: str, queue: asyncio.Queue[str | None]
    ) -> None:
        """注册当前对话轮次的流式分块接收队列。"""
        self._turn_queues[session_id] = queue
        self._default_queue = queue

    def unregister_turn_queue(self, session_id: str) -> None:
        """注销当前对话轮次的流式分块接收队列。"""
        queue = self._turn_queues.pop(session_id, None)
        if self._default_queue is queue:
            self._default_queue = None

    async def request_permission(
        self,
        session_id: str,
        tool_call: ToolCallUpdate,
        options: list[PermissionOption],
        **kwargs: Any,
    ) -> RequestPermissionResponse:
        """处理 ACP Agent 发起的工具调用权限请求。"""
        if self.auto_approve:
            option = _pick_preferred_option(options)
            if option is not None:
                logger.info(
                    "自动批准 ACP 工具调用权限 | session_id: %s | tool: %s | option: %s",
                    session_id,
                    getattr(tool_call, "title", None)
                    or getattr(tool_call, "tool_call_id", ""),
                    option.option_id,
                )
                return RequestPermissionResponse(
                    outcome=AllowedOutcome(
                        option_id=option.option_id, outcome="selected"
                    )
                )
        return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))

    async def session_update(
        self,
        session_id: str,
        update: Any,
        **kwargs: Any,
    ) -> None:
        """接收 ACP Agent 推送的流式会话事件。"""
        if isinstance(update, AgentMessageChunk):
            text = _extract_chunk_text(update.content)
            if text:
                queue = self._turn_queues.get(session_id) or self._default_queue
                if queue is not None:
                    queue.put_nowait(text)
        elif isinstance(update, ToolCallStart):
            logger.debug(
                "ACP Agent 开始工具调用 | session_id: %s | title: %s",
                session_id,
                getattr(update, "title", ""),
            )
        elif isinstance(update, ToolCallProgress):
            logger.debug(
                "ACP Agent 工具调用进度 | session_id: %s | tool_call_id: %s | status: %s",
                session_id,
                getattr(update, "tool_call_id", ""),
                getattr(update, "status", ""),
            )

    def _resolve_fs_path(self, path: str) -> Path:
        """解析文件系统回调路径（支持绝对路径或基于 work_dir 的相对路径）。"""
        p = Path(path)
        if not p.is_absolute():
            p = (self.work_dir / p).resolve()
        return p

    async def read_text_file(
        self,
        session_id: str,
        path: str,
        line: int | None = None,
        limit: int | None = None,
        **kwargs: Any,
    ) -> ReadTextFileResponse:
        """处理 ACP Agent 读取本地文本文件请求。"""
        target = self._resolve_fs_path(path)
        try:
            text = target.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise RequestError.invalid_params(
                {"path": str(target), "reason": "file not found"}
            ) from exc
        if line is not None or limit is not None:
            text = _slice_text(text, line, limit)
        return ReadTextFileResponse(content=text)

    async def write_text_file(
        self,
        session_id: str,
        path: str,
        content: str,
        **kwargs: Any,
    ) -> WriteTextFileResponse:
        """处理 ACP Agent 写入本地文本文件请求。"""
        target = self._resolve_fs_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return WriteTextFileResponse()

    async def create_terminal(
        self,
        session_id: str,
        command: str,
        args: list[str] | None = None,
        env: list[EnvVariable] | None = None,
        cwd: str | None = None,
        output_byte_limit: int | None = None,
        **kwargs: Any,
    ) -> CreateTerminalResponse:
        """为 ACP Agent 创建后台终端子进程。"""
        term_id = f"term-{uuid4().hex[:12]}"
        merged_env = dict(os.environ)
        if env:
            for item in env:
                merged_env[item.name] = item.value

        target_cwd = str(self._resolve_fs_path(cwd)) if cwd else str(self.work_dir)
        resolved_cmd = shutil.which(command) or command
        cmd_args = list(args or [])

        try:
            proc = await asyncio.create_subprocess_exec(
                resolved_cmd,
                *cmd_args,
                stdout=aio_subprocess.PIPE,
                stderr=aio_subprocess.STDOUT,
                cwd=target_cwd,
                env=merged_env,
            )
        except FileNotFoundError:
            shell_line = " ".join([command, *cmd_args]) if cmd_args else command
            proc = await asyncio.create_subprocess_shell(
                shell_line,
                stdout=aio_subprocess.PIPE,
                stderr=aio_subprocess.STDOUT,
                cwd=target_cwd,
                env=merged_env,
            )

        limit = (
            output_byte_limit
            if output_byte_limit and output_byte_limit > 0
            else 1024 * 1024
        )
        managed = _ManagedTerminal(process=proc, output_byte_limit=limit)

        async def _read_stdout() -> None:
            if proc.stdout is None:
                return
            while True:
                chunk = await proc.stdout.read(4096)
                if not chunk:
                    break
                remaining = managed.output_byte_limit - len(managed.buffer)
                if remaining > 0:
                    managed.buffer.extend(chunk[:remaining])
                    if len(chunk) > remaining:
                        managed.truncated = True
                else:
                    managed.truncated = True

        managed.reader_task = asyncio.create_task(_read_stdout())
        self._terminals[term_id] = managed
        return CreateTerminalResponse(terminal_id=term_id)

    async def terminal_output(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> TerminalOutputResponse:
        """获取终端子进程当前已产生的输出。"""
        managed = self._terminals.get(terminal_id)
        if managed is None:
            return TerminalOutputResponse(output="", truncated=False)
        output_str = managed.buffer.decode("utf-8", errors="replace")
        exit_status = None
        if managed.process.returncode is not None:
            exit_status = TerminalExitStatus(exit_code=managed.process.returncode)
        return TerminalOutputResponse(
            output=output_str,
            truncated=managed.truncated,
            exit_status=exit_status,
        )

    async def wait_for_terminal_exit(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> WaitForTerminalExitResponse:
        """等待终端子进程退出并返回退出码。"""
        managed = self._terminals.get(terminal_id)
        if managed is None:
            return WaitForTerminalExitResponse(exit_code=0)
        code = await managed.process.wait()
        if managed.reader_task is not None:
            with contextlib.suppress(Exception):
                await managed.reader_task
        return WaitForTerminalExitResponse(exit_code=code)

    async def kill_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> KillTerminalResponse:
        """终止终端子进程。"""
        managed = self._terminals.get(terminal_id)
        if managed is not None and managed.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                managed.process.kill()
                await managed.process.wait()
        return KillTerminalResponse()

    async def release_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> ReleaseTerminalResponse:
        """释放并清理终端子进程资源。"""
        managed = self._terminals.pop(terminal_id, None)
        if managed is not None:
            if managed.process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    managed.process.kill()
                    await managed.process.wait()
            if managed.reader_task is not None:
                managed.reader_task.cancel()
        return ReleaseTerminalResponse()

    async def create_elicitation(
        self, message: str, mode: ElicitationMode, **kwargs: Any
    ) -> CreateElicitationResponse:
        """处理 ACP 交互式询问请求（后台网关默认拒绝表单弹窗）。"""
        logger.debug("收到 ACP Elicitation 请求 (%s)，自动拒绝", message)
        return DeclineElicitationResponse(action="decline")

    async def complete_elicitation(self, elicitation_id: str, **kwargs: Any) -> None:
        """处理 ACP Elicitation 完成通知。"""
        logger.debug("ACP Elicitation 完成: %s", elicitation_id)

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """处理未知扩展方法请求。"""
        raise RequestError.method_not_found(method)

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        """忽略未知扩展通知。"""
        logger.debug("忽略未知 ACP 扩展通知: %s", method)


class AcpStreamResponse:
    """ACP 单轮对话流式响应包装器。

    既支持 `async for token in response:` 实时消费 `session_update` 流式分块，
    也支持在流式卡片降级时通过 `await response.text()` 或二次迭代获取完整回复文本。
    """

    def __init__(
        self,
        queue: asyncio.Queue[str | None],
        prompt_task: asyncio.Task[Any],
    ) -> None:
        self._queue = queue
        self._prompt_task = prompt_task
        self._chunks: list[str] = []
        self._completed = False
        self._error: BaseException | None = None

    async def _consume_next(self) -> str | None:
        """从队列消费下一个流式分块，直至收到结束哨兵 None。"""
        if self._completed:
            return None

        item = await self._queue.get()
        if item is None:
            self._completed = True
            if self._prompt_task.done():
                exc = self._prompt_task.exception()
                if exc is not None:
                    self._error = exc
                    raise exc
            else:
                try:
                    await self._prompt_task
                except BaseException as exc:
                    self._error = exc
                    raise
            return None

        self._chunks.append(item)
        return item

    def __aiter__(self) -> AsyncIterator[str]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[str]:
        """异步迭代器：若已有历史已消费分块（如流式中断后二次降级迭代），先回放再继续消费剩余流。"""
        if self._error is not None:
            raise self._error

        for cached in list(self._chunks):
            yield cached

        while not self._completed:
            chunk = await self._consume_next()
            if chunk is None:
                break
            yield chunk

    async def text(self) -> str:
        """等待整个 ACP prompt 轮次结束并返回拼接后的完整回复文本。"""
        if self._error is not None:
            raise self._error

        while not self._completed:
            chunk = await self._consume_next()
            if chunk is None:
                break

        return "".join(self._chunks)


class AcpAgentSession:
    """单个会话绑定的 ACP Agent 进程与 Session 生命周期封装。"""

    def __init__(
        self,
        acp_command: str | Sequence[str],
        work_dir: str | Path | None = None,
        acp_model: str | None = None,
        prompt_timeout: float | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.acp_command = acp_command
        self.work_dir = Path(work_dir).resolve() if work_dir else Path.cwd().resolve()
        self.acp_model = acp_model.strip() if acp_model and acp_model.strip() else None
        self.prompt_timeout = prompt_timeout
        self.env = env

        self._exit_stack: AsyncExitStack | None = None
        self._client: AcpBridgeClient | None = None
        self._conn: ClientSideConnection | None = None
        self._process: aio_subprocess.Process | None = None
        self.session_id: str | None = None
        self.config_options: list[Any] | None = None

    async def __aenter__(self) -> Self:
        await self._ensure_connected()
        return self

    async def __aexit__(
        self,
        exc_type: object,
        exc_val: object,
        exc_tb: object,
    ) -> None:
        await self.close()

    def _is_alive(self) -> bool:
        """检查底层 ACP Agent 子进程与连接是否存活。"""
        return (
            self._conn is not None
            and self._process is not None
            and self._process.returncode is None
            and self.session_id is not None
        )

    async def _ensure_connected(self) -> None:
        """确保 ACP Agent 子进程已启动并完成 initialize 与 new_session。"""
        if self._is_alive():
            return

        if self._exit_stack is not None:
            with contextlib.suppress(Exception):
                await self._exit_stack.aclose()
            self._exit_stack = None

        program, args = parse_acp_command(self.acp_command)
        stack = AsyncExitStack()
        client = AcpBridgeClient(work_dir=self.work_dir, auto_approve=True)

        merged_env = dict(os.environ)
        if self.env:
            merged_env.update(self.env)

        logger.info(
            "正在拉起 ACP Agent 子进程 | 命令: %s %s | 工作目录: %s",
            program,
            " ".join(args),
            self.work_dir,
        )

        try:
            conn, proc = await stack.enter_async_context(
                spawn_agent_process(
                    client,
                    program,
                    *args,
                    env=merged_env,
                    cwd=str(self.work_dir),
                )
            )
            init_resp = await conn.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=ClientCapabilities(
                    fs=FileSystemCapabilities(
                        read_text_file=True,
                        write_text_file=True,
                    ),
                    terminal=True,
                ),
                client_info=Implementation(
                    name="channel-bot-cli-acp",
                    title="Channel Bot CLI ACP Gateway",
                    version="0.1.0",
                ),
            )
            logger.info(
                "ACP Agent 初始化成功 | protocol_version: %s",
                init_resp.protocol_version,
            )

            session_resp = await conn.new_session(
                cwd=str(self.work_dir),
                mcp_servers=[],
            )
            self._exit_stack = stack
            self._client = client
            self._conn = conn
            self._process = proc
            self.session_id = session_resp.session_id
            self.config_options = getattr(session_resp, "config_options", None)
            logger.info("已创建 ACP Session | session_id: %s", self.session_id)
            if logger.isEnabledFor(logging.DEBUG):
                serialized_options = (
                    [
                        opt.model_dump(by_alias=True, exclude_none=True)
                        if hasattr(opt, "model_dump")
                        else opt
                        for opt in self.config_options
                    ]
                    if self.config_options
                    else self.config_options
                )
                logger.debug(
                    "ACP Session config_options | session_id: %s | config_options: %s",
                    self.session_id,
                    serialized_options,
                )

            if self.acp_model:
                await self._apply_model_option(conn)
        except BaseException:
            with contextlib.suppress(Exception):
                await stack.aclose()
            raise

    @staticmethod
    def _find_model_config_option(config_options: list[Any] | None) -> Any | None:
        """从 session.config_options 中查找用于设置模型的配置项 (category='model' 或 id='model')。"""
        if not config_options:
            return None
        for opt in config_options:
            category = (
                opt.get("category")
                if isinstance(opt, dict)
                else getattr(opt, "category", None)
            )
            opt_id = (
                opt.get("id") if isinstance(opt, dict) else getattr(opt, "id", None)
            )
            if category == "model" or opt_id == "model":
                return opt
        return None

    @staticmethod
    def _resolve_model_option_value(model_opt: Any, target_model: str) -> str:
        """在模型配置项的候选列表中匹配目标模型值（支持按 value 或 name 匹配）。"""
        raw_options = (
            model_opt.get("options")
            if isinstance(model_opt, dict)
            else getattr(model_opt, "options", None)
        )
        if not raw_options:
            return target_model

        candidates: list[Any] = []
        for item in raw_options:
            sub_opts = (
                item.get("options")
                if isinstance(item, dict)
                else getattr(item, "options", None)
            )
            if sub_opts is not None:
                candidates.extend(sub_opts)
            else:
                candidates.append(item)

        target_lower = target_model.lower()
        for cand in candidates:
            val = (
                cand.get("value")
                if isinstance(cand, dict)
                else getattr(cand, "value", None)
            )
            name = (
                cand.get("name")
                if isinstance(cand, dict)
                else getattr(cand, "name", None)
            )
            if isinstance(val, str) and (
                val == target_model or val.lower() == target_lower
            ):
                return val
            if (
                isinstance(name, str)
                and isinstance(val, str)
                and name.lower() == target_lower
            ):
                return val

        return target_model

    async def _apply_model_option(self, conn: ClientSideConnection) -> None:
        """若服务端支持 model 配置项，则通过 set_config_option 设置目标模型；不支持则静默跳过。"""
        if not self.acp_model or not self.session_id:
            return

        model_opt = self._find_model_config_option(self.config_options)
        if model_opt is None:
            logger.info(
                "当前 ACP Agent 不支持模型配置 (config_options 中无 model 项)，已跳过设置模型: %s",
                self.acp_model,
            )
            return

        config_id = (
            model_opt.get("id")
            if isinstance(model_opt, dict)
            else getattr(model_opt, "id", None)
        ) or "model"
        resolved_value = self._resolve_model_option_value(model_opt, self.acp_model)

        try:
            resp = await conn.set_config_option(
                config_id=str(config_id),
                session_id=self.session_id,
                value=resolved_value,
            )
            updated_options = getattr(resp, "config_options", None)
            if updated_options is not None:
                self.config_options = updated_options
            logger.info(
                "已设置 ACP Session 模型 | session_id: %s | config_id: %s | model: %s",
                self.session_id,
                config_id,
                resolved_value,
            )
        except Exception as err:
            logger.warning(
                "设置 ACP Session 模型 '%s' 未生效 (服务端可能不支持，已忽略): %s",
                self.acp_model,
                err,
            )

    async def chat(self, prompt_input: Any) -> AcpStreamResponse:
        """向 ACP Agent 发送多模态或文本 Prompt，并返回可流式消费的 AcpStreamResponse。"""
        await self._ensure_connected()
        assert self._conn is not None
        assert self._client is not None
        assert self.session_id is not None

        blocks = normalize_prompt_blocks(prompt_input)
        if not blocks:
            blocks = [TextContentBlock(text="")]

        queue: asyncio.Queue[str | None] = asyncio.Queue()
        session_id = self.session_id
        conn = self._conn
        client = self._client
        timeout = self.prompt_timeout

        client.register_turn_queue(session_id, queue)

        async def _run_prompt() -> Any:
            try:
                coro = conn.prompt(session_id=session_id, prompt=blocks)
                if timeout is not None and timeout > 0:
                    return await asyncio.wait_for(coro, timeout=timeout)
                return await coro
            except TimeoutError:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(
                        conn.cancel(session_id=session_id), timeout=2.0
                    )
                raise
            finally:
                client.unregister_turn_queue(session_id)
                queue.put_nowait(None)

        prompt_task = asyncio.create_task(_run_prompt())
        return AcpStreamResponse(queue=queue, prompt_task=prompt_task)

    async def close(self) -> None:
        """关闭当前 ACP 会话连接并终止子进程。"""
        if self._exit_stack is not None:
            with contextlib.suppress(Exception):
                await self._exit_stack.aclose()
            self._exit_stack = None
        self._conn = None
        self._process = None
        self._client = None
        self.session_id = None
        self.config_options = None


class AgentSessionManager:
    """基于 AsyncExitStack 的内存会话管理器，按会话隔离并管理 ACP Agent 实例生命周期。"""

    def __init__(
        self,
        acp_command: str | Sequence[str] | None = None,
        work_dir: str | Path | None = None,
        acp_model: str | None = None,
        agent_factory: Callable[[], Any] | None = None,
        prompt_timeout: float | None = None,
    ) -> None:
        self._exit_stack = AsyncExitStack()
        self._sessions: dict[str, Any] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.acp_command = acp_command
        self.acp_model = acp_model.strip() if acp_model and acp_model.strip() else None
        self.work_dir = Path(work_dir) if work_dir else Path.cwd()
        self.prompt_timeout = prompt_timeout

        logger.info("初始化 ACP 会话管理器 | 工作目录: %s", self.work_dir.resolve())
        if self.acp_command:
            logger.info("配置 ACP 启动命令: %s", self.acp_command)
        if self.acp_model:
            logger.info("配置 ACP 目标模型: %s", self.acp_model)

        self._agent_factory = agent_factory or self._create_default_session

    def _create_default_session(self) -> AcpAgentSession:
        """构建默认的 AcpAgentSession 实例。"""
        if not self.acp_command or (
            isinstance(self.acp_command, str) and not self.acp_command.strip()
        ):
            raise ValueError(
                "未配置 ACP Agent 启动命令，无法创建 Agent 会话（请通过 --acp-command 或 ACP_COMMAND 指定）"
            )
        return AcpAgentSession(
            acp_command=self.acp_command,
            work_dir=self.work_dir,
            acp_model=self.acp_model,
            prompt_timeout=self.prompt_timeout,
        )

    def get_lock(
        self,
        session_key: str | None = None,
        chat_id: str | None = None,
    ) -> asyncio.Lock:
        """获取会话级并发互斥锁，确保同一 session_key 消息串行处理。

        Args:
            session_key: 会话标识符，格式通常为 f"{channel}:{chat_id}"。
            chat_id: 兼容历史调用的参数别名。

        Returns:
            对应会话的 asyncio.Lock 互斥锁。
        """
        key = session_key if session_key is not None else chat_id
        if key is None:
            raise ValueError("必须提供 session_key 或 chat_id")
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        return self._locks[key]

    async def get_or_create_agent(
        self,
        session_key: str | None = None,
        chat_id: str | None = None,
    ) -> Any:
        """获取或初始化会话的 ACP Agent 实例，自动将其上下文托管给 exit_stack。

        Args:
            session_key: 会话标识符，格式通常为 f"{channel}:{chat_id}"。
            chat_id: 兼容历史调用的参数别名。

        Returns:
            托管后的 Agent 会话实例（AcpAgentSession 或自定义实例）。
        """
        key = session_key if session_key is not None else chat_id
        if key is None:
            raise ValueError("必须提供 session_key 或 chat_id")
        if key not in self._sessions:
            logger.info("首次为会话 %s 创建 ACP Agent 会话实例...", key)
            agent = self._agent_factory()
            if hasattr(agent, "__aenter__"):
                managed_agent = await self._exit_stack.enter_async_context(agent)
            else:
                managed_agent = agent
            self._sessions[key] = managed_agent
        return self._sessions[key]

    async def close_all(self) -> None:
        """退出时统一安全地逆序清理并释放所有 ACP Agent 会话与子进程资源。"""
        logger.info("正在关闭并释放所有 ACP Agent 会话...")
        await self._exit_stack.aclose()
        self._sessions.clear()
        self._locks.clear()
        self._exit_stack = AsyncExitStack()
