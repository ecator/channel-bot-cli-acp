"""基于 Agent Client Protocol (ACP) 的多渠道企业级 IM 智能助手与服务网关。"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("channel-bot-cli-acp")
except PackageNotFoundError:  # pragma: no cover
    __version__ = "unknown"

from .agent import (
    AcpAgentSession,
    AcpBridgeClient,
    AcpStreamResponse,
    AgentSessionManager,
    parse_acp_command,
)
from .channels import (
    BaseBotChannel,
    DingTalkBotChannel,
    FeishuBotChannel,
    get_channel,
)
from .config import Config, get_config
from .utils import create_media_from_bytes, normalize_prompt_blocks, setup_logging

__all__ = [
    "AcpAgentSession",
    "AcpBridgeClient",
    "AcpStreamResponse",
    "AgentSessionManager",
    "BaseBotChannel",
    "Config",
    "DingTalkBotChannel",
    "FeishuBotChannel",
    "__version__",
    "create_media_from_bytes",
    "get_channel",
    "get_config",
    "normalize_prompt_blocks",
    "parse_acp_command",
    "setup_logging",
]
