"""工具类模块，提供日志配置与 ACP 多模态 ContentBlock 内存转换功能。"""

from __future__ import annotations

import base64
import logging
import mimetypes
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from acp.schema import (
    AudioContentBlock,
    BlobResourceContents,
    EmbeddedResourceContentBlock,
    ImageContentBlock,
    ResourceContentBlock,
    TextContentBlock,
    TextResourceContents,
)

type ContentBlock = (
    TextContentBlock
    | ImageContentBlock
    | AudioContentBlock
    | ResourceContentBlock
    | EmbeddedResourceContentBlock
)


def format_iso_time(timestamp: float | str | None) -> str:
    """将时间戳（毫秒或秒）转换为带当前时区的 ISO 8601 标准时间字符串。"""
    if timestamp is None or timestamp == "":
        return ""
    try:
        ts = float(timestamp)
        # 兼容毫秒级时间戳（如 13 位数字，> 10^11）
        if ts > 1e11:
            ts /= 1000.0
        return datetime.fromtimestamp(ts).astimezone().isoformat()
    except Exception:
        return str(timestamp)


def setup_logging(level: str = "INFO") -> None:
    """初始化标准 logging 配置。"""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


# 常见纯文本/代码文件扩展名
TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".py",
    ".json",
    ".csv",
    ".xml",
    ".html",
    ".htm",
    ".css",
    ".js",
    ".ts",
    ".jsx",
    ".tsx",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".sh",
    ".bash",
    ".bat",
    ".ps1",
    ".sql",
    ".env",
    ".c",
    ".cpp",
    ".cc",
    ".h",
    ".hpp",
    ".java",
    ".rs",
    ".go",
    ".php",
    ".rb",
    ".log",
}


def guess_mime_type(file_name: str | None, resource_type: str = "file") -> str:
    """根据文件名与资源类型推断 MIME 类型。"""
    if file_name:
        dot_index = file_name.rfind(".")
        ext = file_name[dot_index:].lower() if dot_index != -1 else ""

        if ext == ".json":
            return "application/json"
        if ext == ".csv":
            return "text/csv"
        if ext in {".html", ".htm"}:
            return "text/html"
        if ext == ".css":
            return "text/css"
        if ext == ".js":
            return "text/javascript"
        if ext == ".xml":
            return "text/xml"
        if ext == ".pdf":
            return "application/pdf"
        if ext in TEXT_EXTENSIONS:
            return "text/plain"

        guessed, _ = mimetypes.guess_type(file_name)
        if guessed:
            return guessed

    if resource_type == "image":
        return "image/png"
    if resource_type == "audio":
        return "audio/mp3"
    if resource_type == "video":
        return "video/mp4"

    return "application/octet-stream"


def _detect_magic_mime(data: bytes) -> str | None:
    """通过文件头 Magic Number 识别常见二进制格式的 MIME 类型。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"%PDF"):
        return "application/pdf"
    return None


def create_media_from_bytes(
    data: bytes,
    file_name: str | None = None,
    resource_type: str = "file",
) -> ContentBlock:
    """将内存中的二进制字节转换为 ACP 协议标准的 ContentBlock。

    转换规则：
    1. 图片格式（image/*）-> ImageContentBlock (base64 编码)
    2. 音频格式（audio/*）-> AudioContentBlock (base64 编码)
    3. 文本/代码文件 -> EmbeddedResourceContentBlock(TextResourceContents)
    4. PDF 文档（application/pdf）-> EmbeddedResourceContentBlock(BlobResourceContents)
    5. 未知扩展名但可 UTF-8 解码的普通文件 -> EmbeddedResourceContentBlock(TextResourceContents)
    6. 其他无法直接解析的二进制文件或视频 -> 降级为带有文件描述的 TextContentBlock
    """
    mime_type = guess_mime_type(file_name, resource_type)
    if mime_type == "application/octet-stream":
        magic_mime = _detect_magic_mime(data)
        if magic_mime:
            mime_type = magic_mime

    uri = f"attachment:///{file_name}" if file_name else None

    # 1. 图片类型 -> ImageContentBlock
    if mime_type.startswith("image/"):
        b64_data = base64.b64encode(data).decode("ascii")
        return ImageContentBlock(
            data=b64_data,
            mime_type=mime_type,
            uri=uri,
        )

    # 2. 音频类型 -> AudioContentBlock
    if mime_type.startswith("audio/"):
        b64_data = base64.b64encode(data).decode("ascii")
        return AudioContentBlock(
            data=b64_data,
            mime_type=mime_type,
        )

    # 3. 已知文本/代码类型 -> EmbeddedResourceContentBlock (TextResourceContents)
    is_known_text = mime_type.startswith("text/") or mime_type in {
        "application/json",
        "application/xml",
        "application/javascript",
    }
    if is_known_text:
        try:
            text_content = data.decode("utf-8")
            return EmbeddedResourceContentBlock(
                resource=TextResourceContents(
                    uri=uri or "attachment:///document.txt",
                    text=text_content,
                    mime_type=mime_type,
                )
            )
        except UnicodeDecodeError:
            pass

    # 4. PDF 文档 -> EmbeddedResourceContentBlock (BlobResourceContents)
    if mime_type == "application/pdf":
        b64_data = base64.b64encode(data).decode("ascii")
        return EmbeddedResourceContentBlock(
            resource=BlobResourceContents(
                uri=uri or "attachment:///document.pdf",
                blob=b64_data,
                mime_type="application/pdf",
            )
        )

    # 5. 普通未知扩展名文件尝试 UTF-8 文本解码（排除显式标记为 video 的二进制流）
    if resource_type != "video":
        try:
            text_content = data.decode("utf-8")
            return EmbeddedResourceContentBlock(
                resource=TextResourceContents(
                    uri=uri or "attachment:///document.txt",
                    text=text_content,
                    mime_type="text/plain",
                )
            )
        except UnicodeDecodeError:
            pass

    # 6. 无法直接解析的二进制文件，降级为带文件描述的 TextContentBlock
    desc = file_name or "未知文件名"
    return TextContentBlock(
        text=f"[用户上传了附件文件: {desc}，大小: {len(data)} 字节，暂不支持该格式直接解析]"
    )


def normalize_prompt_blocks(prompt_input: Any) -> list[ContentBlock]:
    """将任意输入（字符串、ContentBlock 或其序列）归一化为 ACP ContentBlock 列表。"""
    if prompt_input is None:
        return []

    if isinstance(prompt_input, str):
        return [TextContentBlock(text=prompt_input)] if prompt_input else []

    if isinstance(
        prompt_input,
        (
            TextContentBlock,
            ImageContentBlock,
            AudioContentBlock,
            ResourceContentBlock,
            EmbeddedResourceContentBlock,
        ),
    ):
        return [prompt_input]

    if isinstance(prompt_input, Iterable) and not isinstance(
        prompt_input, (bytes, bytearray, dict)
    ):
        blocks: list[ContentBlock] = []
        for item in prompt_input:
            blocks.extend(normalize_prompt_blocks(item))
        return blocks

    return [TextContentBlock(text=str(prompt_input))]
