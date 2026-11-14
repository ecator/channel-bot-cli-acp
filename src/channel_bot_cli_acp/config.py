"""配置管理模块。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import find_dotenv, load_dotenv


def load_env_file(env_path: str | Path | None = None) -> bool:
    """加载 .env 环境变量文件。

    若指定 env_path 则优先加载该文件；
    若未指定，则通过 find_dotenv(usecwd=True) 自动从当前工作目录及上层目录查找并加载。
    """
    if env_path:
        target = Path(env_path)
        if target.is_file():
            return load_dotenv(target, override=True)
        return False

    cwd_env = find_dotenv(usecwd=True)
    if cwd_env:
        return load_dotenv(cwd_env, override=True)
    return False


@dataclass(init=False)
class Config:
    """机器人与 ACP 网关服务配置项。"""

    dd_client_id: str = ""
    dd_client_secret: str = ""
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_domain: str | None = None
    acp_command: str | None = None
    acp_model: str | None = None
    log_level: str = "INFO"

    def __init__(
        self,
        dd_client_id: str = "",
        dd_client_secret: str = "",
        feishu_app_id: str = "",
        feishu_app_secret: str = "",
        feishu_domain: str | None = None,
        acp_command: str | None = None,
        acp_model: str | None = None,
        log_level: str = "INFO",
        *,
        lark_app_id: str | None = None,
        lark_app_secret: str | None = None,
        lark_domain: str | None = None,
    ) -> None:
        self.dd_client_id = dd_client_id
        self.dd_client_secret = dd_client_secret
        self.feishu_app_id = feishu_app_id or (lark_app_id or "")
        self.feishu_app_secret = feishu_app_secret or (lark_app_secret or "")
        self.feishu_domain = feishu_domain if feishu_domain is not None else lark_domain
        self.acp_command = (
            acp_command.strip() if acp_command and acp_command.strip() else None
        )
        self.acp_model = acp_model.strip() if acp_model and acp_model.strip() else None
        self.log_level = log_level

    @property
    def lark_app_id(self) -> str:
        """向后兼容属性：返回 feishu_app_id。"""
        return self.feishu_app_id

    @lark_app_id.setter
    def lark_app_id(self, value: str) -> None:
        self.feishu_app_id = value

    @property
    def lark_app_secret(self) -> str:
        """向后兼容属性：返回 feishu_app_secret。"""
        return self.feishu_app_secret

    @lark_app_secret.setter
    def lark_app_secret(self, value: str) -> None:
        self.feishu_app_secret = value

    @property
    def lark_domain(self) -> str | None:
        """向后兼容属性：返回 feishu_domain。"""
        return self.feishu_domain

    @lark_domain.setter
    def lark_domain(self, value: str | None) -> None:
        self.feishu_domain = value

    @classmethod
    def from_env(cls) -> Config:
        """从环境变量读取配置。

        优先级说明：
        - 飞书凭据优先读取 FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_DOMAIN，
          若未设置则降级回退至历史兼容变量 LARK_APP_ID / LARK_APP_SECRET / LARK_DOMAIN。
        - 钉钉凭据读取 DD_CLIENT_ID / DD_CLIENT_SECRET。
        - ACP 启动命令优先读取 ACP_COMMAND，兼容 ACP_AGENT_COMMAND。
        """
        feishu_app_id = (
            os.getenv("FEISHU_APP_ID", "").strip()
            or os.getenv("LARK_APP_ID", "").strip()
        )
        feishu_app_secret = (
            os.getenv("FEISHU_APP_SECRET", "").strip()
            or os.getenv("LARK_APP_SECRET", "").strip()
        )
        feishu_domain = (
            os.getenv("FEISHU_DOMAIN", "").strip()
            or os.getenv("LARK_DOMAIN", "").strip()
            or None
        )
        dd_client_id = os.getenv("DD_CLIENT_ID", "").strip()
        dd_client_secret = os.getenv("DD_CLIENT_SECRET", "").strip()
        acp_command = (
            os.getenv("ACP_COMMAND", "").strip()
            or os.getenv("ACP_AGENT_COMMAND", "").strip()
            or None
        )
        acp_model = os.getenv("ACP_MODEL", "").strip() or None
        log_level = os.getenv("LOG_LEVEL", "INFO").strip()

        return cls(
            dd_client_id=dd_client_id,
            dd_client_secret=dd_client_secret,
            feishu_app_id=feishu_app_id,
            feishu_app_secret=feishu_app_secret,
            feishu_domain=feishu_domain,
            acp_command=acp_command,
            acp_model=acp_model,
            log_level=log_level,
        )

    def validate_channel(self, channel: str) -> None:
        """校验指定渠道的关键凭据是否已配置。

        参数:
            channel: 渠道名称，支持 "dingtalk" (或 "dd")、"feishu" (或 "lark") 或 "all"（不区分大小写）。

        异常:
            ValueError: 当渠道名称不支持或关键凭据缺失时抛出明确描述。
        """
        ch = channel.strip().lower()
        if ch in ("dingtalk", "dd"):
            if not self.dd_client_id and not self.dd_client_secret:
                raise ValueError(
                    "请在环境变量或 .env 中配置 DD_CLIENT_ID 与 DD_CLIENT_SECRET（钉钉凭据未配置）"
                )
            if not self.dd_client_id:
                raise ValueError(
                    "请在环境变量或 .env 中配置 DD_CLIENT_ID（钉钉 Client ID 未配置）"
                )
            if not self.dd_client_secret:
                raise ValueError(
                    "请在环境变量或 .env 中配置 DD_CLIENT_SECRET（钉钉 Client Secret 未配置）"
                )
        elif ch in ("feishu", "lark"):
            if not self.feishu_app_id and not self.feishu_app_secret:
                raise ValueError(
                    "请在环境变量或 .env 中配置 FEISHU_APP_ID (或 LARK_APP_ID) 与 "
                    "FEISHU_APP_SECRET (或 LARK_APP_SECRET)（飞书凭据未配置）"
                )
            if not self.feishu_app_id:
                raise ValueError(
                    "请在环境变量或 .env 中配置 FEISHU_APP_ID (或 LARK_APP_ID)（飞书 App ID 未配置）"
                )
            if not self.feishu_app_secret:
                raise ValueError(
                    "请在环境变量或 .env 中配置 FEISHU_APP_SECRET (或 LARK_APP_SECRET)（飞书 App Secret 未配置）"
                )
        elif ch == "all":
            self.validate_channel("dingtalk")
            self.validate_channel("feishu")
        else:
            raise ValueError(
                f"不支持的渠道类型: {channel!r}。仅支持 'dingtalk'、'feishu' 或 'all'"
            )

    def validate_acp_command(self, acp_command: str | None = None) -> str:
        """校验 ACP Agent 启动命令是否已提供（仅在 listen/serve 监听模式下需要）。

        参数:
            acp_command: 可选的显式覆盖命令字符串。

        返回:
            去除首尾空白后的有效 ACP Agent 启动命令字符串。

        异常:
            ValueError: 当未提供有效 ACP Agent 启动命令时抛出。
        """
        effective = (acp_command if acp_command is not None else self.acp_command) or ""
        effective = effective.strip()
        if not effective:
            raise ValueError(
                "启动服务监听模式必须提供 ACP Agent 启动命令（请通过 --acp-command 参数或环境变量 ACP_COMMAND 指定）"
            )
        self.acp_command = effective
        return effective

    def infer_default_channel(self) -> str:
        """根据配置的凭据推断默认渠道类型。

        策略：
        1. 若钉钉凭据已配置（dd_client_id 与 dd_client_secret），优先返回 "dingtalk"；
        2. 若仅配置了飞书凭据（feishu_app_id 与 feishu_app_secret），返回 "feishu"；
        3. 若均未完整配置或无法推断，默认返回 "dingtalk"。
        """
        has_dd = bool(self.dd_client_id and self.dd_client_secret)
        has_feishu = bool(self.feishu_app_id and self.feishu_app_secret)

        if has_dd:
            return "dingtalk"
        if has_feishu:
            return "feishu"
        return "dingtalk"

    def validate(self) -> None:
        """校验默认渠道凭据是否已配置。"""
        channel = self.infer_default_channel()
        self.validate_channel(channel)


def get_config() -> Config:
    """获取配置实例。"""
    return Config.from_env()
