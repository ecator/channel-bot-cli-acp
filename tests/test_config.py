"""配置模块单元测试。"""

from __future__ import annotations

import pytest

from channel_bot_cli_acp.config import Config, get_config, load_env_file


def test_config_init_and_lark_compat() -> None:
    cfg = Config(
        dd_client_id="dd_id",
        dd_client_secret="dd_sec",
        lark_app_id="cli_lark",
        lark_app_secret="sec_lark",
        lark_domain="https://open.larksuite.com",
        acp_command="gemini --acp",
    )
    assert cfg.feishu_app_id == "cli_lark"
    assert cfg.lark_app_id == "cli_lark"
    assert cfg.feishu_app_secret == "sec_lark"
    assert cfg.lark_app_secret == "sec_lark"
    assert cfg.feishu_domain == "https://open.larksuite.com"
    assert cfg.lark_domain == "https://open.larksuite.com"
    assert cfg.acp_command == "gemini --acp"

    cfg.lark_app_id = "cli_new"
    cfg.lark_app_secret = "sec_new"
    cfg.lark_domain = "https://open.feishu.cn"
    assert cfg.feishu_app_id == "cli_new"
    assert cfg.feishu_app_secret == "sec_new"
    assert cfg.feishu_domain == "https://open.feishu.cn"


def test_config_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DD_CLIENT_ID", "dd_env_id")
    monkeypatch.setenv("DD_CLIENT_SECRET", "dd_env_secret")
    monkeypatch.setenv("FEISHU_APP_ID", "fs_env_id")
    monkeypatch.setenv("FEISHU_APP_SECRET", "fs_env_secret")
    monkeypatch.setenv("ACP_COMMAND", "uv run my_agent.py")
    monkeypatch.setenv("ACP_MODEL", "gemini-3.8-flash")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")

    cfg = get_config()
    assert cfg.dd_client_id == "dd_env_id"
    assert cfg.dd_client_secret == "dd_env_secret"
    assert cfg.feishu_app_id == "fs_env_id"
    assert cfg.feishu_app_secret == "fs_env_secret"
    assert cfg.acp_command == "uv run my_agent.py"
    assert cfg.acp_model == "gemini-3.8-flash"
    assert cfg.log_level == "DEBUG"


def test_config_validate_channel_and_acp() -> None:
    # 仅配置渠道凭据、未配置 acp_command 时，validate_channel 依然通过（支持 send 模式）
    cfg = Config(dd_client_id="dd_id", dd_client_secret="dd_sec")
    cfg.validate_channel("dingtalk")
    assert cfg.infer_default_channel() == "dingtalk"

    # 但 validate_acp_command 在未提供命令时必须报错（用于 listen 模式）
    with pytest.raises(ValueError, match="ACP Agent 启动命令"):
        cfg.validate_acp_command()

    # 显式传入或配置 acp_command 后校验通过
    assert cfg.validate_acp_command("gemini --acp") == "gemini --acp"
    assert cfg.acp_command == "gemini --acp"


def test_config_validate_errors() -> None:
    cfg = Config()
    with pytest.raises(ValueError, match="DD_CLIENT_ID"):
        cfg.validate_channel("dingtalk")
    with pytest.raises(ValueError, match="FEISHU_APP_ID"):
        cfg.validate_channel("feishu")
    with pytest.raises(ValueError, match="不支持的渠道类型"):
        cfg.validate_channel("slack")


def test_load_env_file(
    tmp_path: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("ACP_COMMAND=test-agent --acp\n", encoding="utf-8")
    monkeypatch.delenv("ACP_COMMAND", raising=False)

    assert load_env_file(env_file) is True
    cfg = Config.from_env()
    assert cfg.acp_command == "test-agent --acp"
