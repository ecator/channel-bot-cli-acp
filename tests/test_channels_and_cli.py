"""飞书与钉钉通道适配器及 CLI 单元测试。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from channel_bot_cli_acp.agent import AgentSessionManager
from channel_bot_cli_acp.channels import (
    DingTalkBotChannel,
    FeishuBotChannel,
    get_channel,
)
from channel_bot_cli_acp.cli import create_parser, main
from channel_bot_cli_acp.config import Config


class _FakeStreamResponse:
    def __init__(self, tokens: list[str]) -> None:
        self._tokens = tokens

    def __aiter__(self):
        async def _gen():
            for t in self._tokens:
                yield t

        return _gen()

    async def text(self) -> str:
        return "".join(self._tokens)


class _FakeAgent:
    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens
        self.received_inputs: list[Any] = []

    async def chat(self, agent_input: Any) -> _FakeStreamResponse:
        self.received_inputs.append(agent_input)
        return _FakeStreamResponse(self.tokens)


async def test_feishu_channel_on_message_and_send(tmp_path: Path) -> None:
    cfg = Config(feishu_app_id="cli_test", feishu_app_secret="sec_test")
    fake_agent = _FakeAgent(["你好，", "这是来自 ACP Agent 的流式回复！"])
    session_mgr = AgentSessionManager(agent_factory=lambda: fake_agent)

    mock_lark = MagicMock()
    mock_lark.add_typing_reaction = AsyncMock(return_value="react_1")
    mock_lark.remove_typing_reaction = AsyncMock()
    mock_lark.download_resource = AsyncMock(return_value=b"\x89PNG\r\n\x1a\nfake")

    streamed_chunks: list[str] = []

    async def fake_stream(chat_id: str, payload: dict[str, Any]) -> None:
        producer = payload["markdown"]

        class _Streamer:
            async def append(self, token: str) -> None:
                streamed_chunks.append(token)

        await producer(_Streamer())

    mock_lark.stream = AsyncMock(side_effect=fake_stream)
    mock_lark.send = AsyncMock(return_value={"message_id": "om_123"})

    bot = FeishuBotChannel(
        config=cfg,
        session_manager=session_mgr,
        channel=mock_lark,
    )

    msg = SimpleNamespace(
        sender_is_bot=False,
        chat_id="oc_group_1",
        message_id="om_in_1",
        id="om_in_1",
        sender_id="ou_user_1",
        sender_name="Alice",
        content_text="请分析这张图",
        create_time=1700000000,
        chat_type="group",
        resources=[
            SimpleNamespace(file_key="img_k1", type="image", file_name="demo.png")
        ],
    )

    await bot.on_message(msg)
    assert "".join(streamed_chunks) == "你好，这是来自 ACP Agent 的流式回复！"
    assert len(fake_agent.received_inputs) == 1
    mock_lark.add_typing_reaction.assert_awaited_once_with("om_in_1")
    mock_lark.remove_typing_reaction.assert_awaited_once_with("om_in_1", "react_1")

    # 测试主动发送消息 (无需 acp_command)
    img_path = tmp_path / "pic.png"
    img_path.write_bytes(b"\x89PNG\r\n\x1a\n")
    res = await bot.send_message(
        chat_id="feishu:oc_group_1",
        message="图片说明",
        file_paths=[str(img_path)],
    )
    assert res == {"message_id": "om_123"}
    await bot.close()


async def test_dingtalk_channel_on_message_and_fallback() -> None:
    cfg = Config(dd_client_id="dd_id", dd_client_secret="dd_sec")
    fake_agent = _FakeAgent(["# 标题\n", "钉钉降级回复内容"])
    session_mgr = AgentSessionManager(agent_factory=lambda: fake_agent)

    mock_dd = MagicMock()
    mock_dd.mark_thinking = AsyncMock()
    mock_dd.mark_done = AsyncMock()
    mock_dd.close = MagicMock()

    bot = DingTalkBotChannel(
        config=cfg,
        session_manager=session_mgr,
        channel=mock_dd,
    )

    reply = MagicMock()
    # 模拟 AI Card 流式失败，触发自动降级为 reply.markdown
    reply.stream = AsyncMock(side_effect=RuntimeError("card permission denied"))
    reply.markdown = AsyncMock()
    reply.text = AsyncMock()

    msg = SimpleNamespace(
        conversation_id="cid_test_group",
        msg_id="msg_dd_1",
        text="你好钉钉",
        msg_type="text",
        conversation_type="group",
        sender_id="staff_001",
        sender_nick="Bob",
        create_at=1700000000000,
        resources=[],
    )

    await bot.on_message(msg, reply)
    reply.markdown.assert_awaited_once_with(
        title="标题",
        text="# 标题\n钉钉降级回复内容",
    )
    mock_dd.mark_thinking.assert_awaited_once_with("cid_test_group", "msg_dd_1")
    mock_dd.mark_done.assert_awaited_once_with("cid_test_group", "msg_dd_1")
    await bot.close()


async def test_dingtalk_send_message_and_sdk_sample_file(tmp_path: Path) -> None:
    import json

    from dingtalk_channel_sdk import Config as DDConfig
    from dingtalk_channel_sdk import ProactiveSender, SendTarget

    # 1. 验证 SDK ProactiveSender.send_file 发送标准 sampleFile 载荷且自动补齐 @ 前缀
    dd_cfg = DDConfig(client_id="ding_test", client_secret="sec_test")
    mock_cards = MagicMock()
    mock_cards._call = AsyncMock(return_value={"processQueryKey": "pqk_1"})
    sender = ProactiveSender(dd_cfg, mock_cards)

    await sender.send_file(
        SendTarget(conversation_id="cid_group_1"),
        file_name="/tmp/项目报表.xlsx",
        raw_media_id="lAzPD0uflhiVJNHO",
    )
    mock_cards._call.assert_awaited_once()
    call_args = mock_cards._call.await_args.args
    assert call_args[0] == "POST"
    assert call_args[1] == "/v1.0/robot/groupMessages/send"
    body = call_args[2]
    assert body["msgKey"] == "sampleFile"
    assert json.loads(body["msgParam"]) == {
        "mediaId": "@lAzPD0uflhiVJNHO",
        "fileName": "项目报表.xlsx",
        "fileType": "xlsx",
    }

    mock_cards._call.reset_mock()
    await sender.send_video(
        SendTarget(conversation_id="cid_group_1"),
        raw_video_media_id="vid_001",
        raw_pic_media_id="pic_001",
        duration=15,
        video_type="mp4",
        width=1280,
        height=720,
    )
    vid_body = mock_cards._call.await_args.args[2]
    assert vid_body["msgKey"] == "sampleVideo"
    assert json.loads(vid_body["msgParam"]) == {
        "duration": "15",
        "videoMediaId": "@vid_001",
        "videoType": "mp4",
        "picMediaId": "@pic_001",
        "width": "1280",
        "height": "720",
    }

    # 2. 验证 DingTalkBotChannel.send_message 对图片、视频、音频、普通文件分别调用对应方法
    cfg = Config(dd_client_id="dd_id", dd_client_secret="dd_sec")
    mock_dd = MagicMock()
    mock_dd.oapi = MagicMock()
    mock_dd.oapi.upload_media = AsyncMock(
        side_effect=[
            {
                "mediaId": "img_123",
                "rawMediaId": "@img_123",
                "downloadUrl": "https://down.dingtalk.com/media/img_123",
            },
            {
                "mediaId": "vid_789",
                "rawMediaId": "@vid_789",
            },
            {
                "mediaId": "cover_789",
                "rawMediaId": "@cover_789",
            },
            {
                "mediaId": "aud_321",
                "rawMediaId": "@aud_321",
            },
            {
                "mediaId": "file_456",
                "rawMediaId": "@file_456",
                "downloadUrl": "https://down.dingtalk.com/media/file_456",
            },
        ]
    )
    mock_dd.send_image = AsyncMock()
    mock_dd.send_video = AsyncMock()
    mock_dd.send_audio = AsyncMock()
    mock_dd.send_file = AsyncMock()
    mock_dd.send_markdown = AsyncMock()
    mock_dd.close = MagicMock()

    bot = DingTalkBotChannel(config=cfg, channel=mock_dd)

    img_file = tmp_path / "chart.png"
    img_file.write_bytes(b"\x89PNG\r\n\x1a\n")
    vid_file = tmp_path / "demo.mp4"
    vid_file.write_bytes(b"\x00\x00\x00\x14ftypisom\x00\x00\x02\x00isom")
    aud_file = tmp_path / "voice.amr"
    aud_file.write_bytes(b"#!AMR\n" + (bytes([0x04]) + b"\x00" * 12) * 50)
    pdf_file = tmp_path / "report.pdf"
    pdf_file.write_bytes(b"%PDF-1.4 demo")

    res = await bot.send_message(
        chat_id="dingtalk:cid_group_1",
        message="请查收多媒体与报表",
        file_paths=[str(img_file), str(vid_file), str(aud_file), str(pdf_file)],
    )
    assert len(res) == 5
    mock_dd.send_image.assert_awaited_once_with(
        SendTarget(conversation_id="cid_group_1"),
        "@img_123",
    )
    mock_dd.send_video.assert_awaited_once_with(
        SendTarget(conversation_id="cid_group_1"),
        raw_video_media_id="@vid_789",
        raw_pic_media_id="@cover_789",
        duration=5,
        video_type="mp4",
        width=None,
        height=None,
    )
    mock_dd.send_audio.assert_awaited_once_with(
        SendTarget(conversation_id="cid_group_1"),
        raw_media_id="@aud_321",
        duration_ms=1000,
    )
    mock_dd.send_file.assert_awaited_once_with(
        SendTarget(conversation_id="cid_group_1"),
        file_name="report.pdf",
        raw_media_id="@file_456",
        file_type="pdf",
    )
    mock_dd.send_markdown.assert_awaited_once_with(
        SendTarget(conversation_id="cid_group_1"),
        title="请查收多媒体与报表",
        text="请查收多媒体与报表",
    )
    await bot.close()


def test_get_channel_factory() -> None:
    cfg = Config(
        dd_client_id="dd_id",
        dd_client_secret="dd_sec",
        feishu_app_id="fs_id",
        feishu_app_secret="fs_sec",
    )
    dd_ch = get_channel("dingtalk", config=cfg, channel=MagicMock())
    fs_ch = get_channel("feishu", config=cfg, channel=MagicMock())
    assert isinstance(dd_ch, DingTalkBotChannel)
    assert isinstance(fs_ch, FeishuBotChannel)

    with pytest.raises(ValueError, match="不支持"):
        get_channel("unknown", config=cfg)


def test_cli_listen_requires_acp_command_while_send_does_not(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DD_CLIENT_ID", "dd_id")
    monkeypatch.setenv("DD_CLIENT_SECRET", "dd_sec")
    monkeypatch.delenv("ACP_COMMAND", raising=False)
    monkeypatch.delenv("ACP_AGENT_COMMAND", raising=False)
    monkeypatch.setattr("channel_bot_cli_acp.cli.load_env_file", lambda *_: False)

    # 1. listen 未提供 --acp-command 且无 ACP_COMMAND 时必须报错退出 (exit code 1)
    code_listen_fail = main(["listen", "--channel", "dingtalk"])
    assert code_listen_fail == 1
    captured = capsys.readouterr()
    assert "ACP Agent 启动命令" in captured.err

    # 2. listen 提供 --acp-command 时校验通过并进入 run_listen
    called_listen: dict[str, Any] = {}

    async def fake_run_listen(**kwargs: Any) -> None:
        called_listen.update(kwargs)

    monkeypatch.setattr("channel_bot_cli_acp.cli.run_listen", fake_run_listen)
    code_listen_ok = main(
        [
            "listen",
            "--channel",
            "dingtalk",
            "--acp-command",
            "gemini --acp",
            "--acp-model",
            "gemini-3.8-flash",
        ]
    )
    assert code_listen_ok == 0
    assert called_listen["acp_command"] == "gemini --acp"
    assert called_listen["acp_model"] == "gemini-3.8-flash"

    # 3. send 模式在未提供 --acp-command 时无需 ACP 启动命令即可直接成功发送
    called_send: dict[str, Any] = {}

    async def fake_run_send(**kwargs: Any) -> None:
        called_send.update(kwargs)

    monkeypatch.setattr("channel_bot_cli_acp.cli.run_send", fake_run_send)
    code_send_ok = main(
        ["send", "--channel", "dingtalk", "-c", "cid_123", "-m", "通知消息"]
    )
    assert code_send_ok == 0
    assert called_send["chat_id"] == "cid_123"
    assert called_send["message"] == "通知消息"


def test_cli_parser_and_version(capsys: pytest.CaptureFixture[str]) -> None:
    parser = create_parser()
    args = parser.parse_args(["listen", "-a", "my-agent --acp", "-c", "oc_123"])
    assert args.listen_acp_command == "my-agent --acp"
    assert args.chat_id == "oc_123"

    assert main(["version"]) == 0
    out = capsys.readouterr().out
    assert "channel-bot-cli-acp" in out
