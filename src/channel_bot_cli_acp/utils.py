"""工具类模块，提供日志配置与 ACP 多模态 ContentBlock 内存转换功能。"""

from __future__ import annotations

import base64
import contextlib
import io
import logging
import mimetypes
import struct
import wave
import zlib
from collections.abc import Iterable
from datetime import datetime
from typing import Any

import av
import mutagen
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


_AMR_NB_FRAME_SIZES = (13, 14, 16, 18, 20, 21, 27, 32, 6, 7, 6, 6, 1, 1, 1, 1)
_AMR_WB_FRAME_SIZES = (18, 24, 33, 37, 41, 47, 51, 59, 61, 6, 1, 1, 1, 1, 1, 1)


def _parse_amr_duration_ms(data: bytes) -> int | None:
    """纯 Python 解析 AMR-NB / AMR-WB 语音文件的毫秒时长（每帧固定 20ms）。"""
    if data.startswith(b"#!AMR\n"):
        pos = 6
        sizes = _AMR_NB_FRAME_SIZES
    elif data.startswith(b"#!AMR-WB\n"):
        pos = 9
        sizes = _AMR_WB_FRAME_SIZES
    else:
        return None

    frames = 0
    total_len = len(data)
    while pos < total_len:
        ft = (data[pos] >> 3) & 0x0F
        step = sizes[ft]
        if step <= 0 or pos + step > total_len:
            break
        pos += step
        frames += 1

    return max(1000, frames * 20) if frames > 0 else None


def _parse_mp4_boxes(data: bytes) -> tuple[float | None, int | None, int | None]:
    """纯 Python 解析 ISO BMFF (MP4/MOV/M4A) 的 mvhd 时长(秒)与 tkhd 视频宽高(px)。"""
    duration_sec: float | None = None
    width: int | None = None
    height: int | None = None
    container_types = {b"moov", b"trak", b"mdia"}

    def _walk(start: int, end: int) -> None:
        nonlocal duration_sec, width, height
        offset = start
        while offset + 8 <= end:
            size, box_type = struct.unpack(">I4s", data[offset : offset + 8])
            hdr_len = 8
            if size == 1:
                if offset + 16 > end:
                    break
                size = struct.unpack(">Q", data[offset + 8 : offset + 16])[0]
                hdr_len = 16
            elif size == 0:
                size = end - offset

            if size < hdr_len or offset + size > end:
                break

            payload_start = offset + hdr_len
            payload_end = offset + size
            payload = data[payload_start:payload_end]

            if box_type in container_types:
                _walk(payload_start, payload_end)
            elif box_type == b"mvhd" and len(payload) >= 20:
                version = payload[0]
                if version == 0 and len(payload) >= 20:
                    timescale, dur = struct.unpack(">II", payload[12:20])
                    if timescale > 0 and dur > 0 and dur != 0xFFFFFFFF:
                        duration_sec = dur / timescale
                elif version == 1 and len(payload) >= 32:
                    timescale, dur = struct.unpack(">IQ", payload[20:32])
                    if timescale > 0 and dur > 0 and dur != 0xFFFFFFFFFFFFFFFF:
                        duration_sec = dur / timescale
            elif box_type == b"tkhd" and len(payload) >= 84:
                version = payload[0]
                if version == 0 and len(payload) >= 84:
                    w_fixed, h_fixed = struct.unpack(">II", payload[76:84])
                elif version == 1 and len(payload) >= 96:
                    w_fixed, h_fixed = struct.unpack(">II", payload[88:96])
                else:
                    w_fixed, h_fixed = 0, 0
                w, h = w_fixed >> 16, h_fixed >> 16
                if w > 0 and h > 0:
                    width, height = w, h

            offset += size

    with contextlib.suppress(Exception):
        _walk(0, len(data))
    return duration_sec, width, height


def extract_audio_duration_ms(data: bytes, file_name: str = "") -> int:
    """纯 Python 提取音频文件时长（毫秒），不依赖外部 ffmpeg。"""
    if not data:
        return 1000

    # 1. 优先尝试 AMR 帧精确解析
    amr_ms = _parse_amr_duration_ms(data)
    if amr_ms is not None:
        return amr_ms

    # 2. 使用 PyAV (av) 内存解析容器/音频流时长
    with contextlib.suppress(Exception), av.open(io.BytesIO(data)) as container:
        if container.streams.audio:
            astream = container.streams.audio[0]
            if astream.duration and astream.time_base:
                dur_s = float(astream.duration * astream.time_base)
                if dur_s > 0:
                    return max(1000, round(dur_s * 1000))
        if container.duration and container.duration > 0:
            dur_s = float(container.duration) / av.time_base
            if dur_s > 0:
                return max(1000, round(dur_s * 1000))

    # 3. 使用 mutagen 解析 MP3 / OGG / WAV / FLAC / M4A / AAC / WMA / OPUS 等格式
    with contextlib.suppress(Exception):
        audio = mutagen.File(io.BytesIO(data), filename=file_name or None)
        info = getattr(audio, "info", None)
        length = getattr(info, "length", 0.0) if info is not None else 0.0
        if isinstance(length, (int, float)) and length > 0:
            return max(1000, round(length * 1000))

    # 4. 标准库 wave 解析 WAV
    if data.startswith(b"RIFF") or (file_name and file_name.lower().endswith(".wav")):
        with contextlib.suppress(Exception), wave.open(io.BytesIO(data), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.getnframes()
            if rate > 0 and frames > 0:
                return max(1000, round(frames / rate * 1000))

    # 5. MP4/M4A mvhd Box 解析
    dur_sec, _, _ = _parse_mp4_boxes(data)
    if dur_sec is not None and dur_sec > 0:
        return max(1000, round(dur_sec * 1000))

    # 6. 根据字节大小合理估算兜底（按约 16KB/s 估算，范围 1s ~ 60s）
    estimated_ms = int(len(data) / 16000 * 1000)
    return max(1000, min(60000, estimated_ms))


def build_default_video_cover_png() -> bytes:
    """纯 Python (zlib + struct) 生成带居中播放图标的 16:9 视频默认封面 PNG。"""
    w, h = 160, 90
    cx, cy = w // 2, h // 2
    rows: list[bytes] = []
    for y in range(h):
        row = bytearray([0])  # PNG filter type 0 (None)
        for x in range(w):
            dx, dy = x - cx, y - cy
            in_circle = (dx * dx + dy * dy) <= 22 * 22
            in_triangle = (-6 <= dx <= 10) and (abs(dy) <= (10 - dx) * 0.65)
            if in_triangle:
                row.extend((255, 255, 255))
            elif in_circle:
                row.extend((55, 115, 245))
            else:
                row.extend((30, 34, 42))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def _chunk(ctype: bytes, chunk_data: bytes) -> bytes:
        crc = zlib.crc32(ctype + chunk_data) & 0xFFFFFFFF
        return (
            struct.pack(">I", len(chunk_data))
            + ctype
            + chunk_data
            + struct.pack(">I", crc)
        )

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, 9))
        + _chunk(b"IEND", b"")
    )


def _encode_video_frame_to_jpeg(frame: Any) -> bytes | None:
    """使用 PyAV 在内存中将解码后的视频帧编码为 JPEG 字节流。"""
    with contextlib.suppress(Exception):
        out_buf = io.BytesIO()
        with av.open(out_buf, mode="w", format="mjpeg") as out_container:
            out_stream = out_container.add_stream("mjpeg", rate=1)
            out_stream.width = frame.width
            out_stream.height = frame.height
            out_stream.pix_fmt = "yuvj420p"
            reformatted = frame.reformat(format="yuvj420p")
            for pkt in out_stream.encode(reformatted):
                out_container.mux(pkt)
            for pkt in out_stream.encode(None):
                out_container.mux(pkt)
        jpeg_bytes = out_buf.getvalue()
        if jpeg_bytes:
            return jpeg_bytes
    return None


def extract_video_metadata(data: bytes, file_name: str = "") -> dict[str, Any]:
    """纯 Python 提取视频时长(秒)、宽高(px)与真实视频帧封面图字节，不依赖外部 ffmpeg 程序。"""
    duration_sec: float | None = None
    width: int | None = None
    height: int | None = None
    cover_bytes: bytes | None = None
    cover_mime: str = "image/png"

    # 1. 优先使用 PyAV (av) 内存解码视频流，提取真实时长、分辨率与视频画面帧封面
    with contextlib.suppress(Exception), av.open(io.BytesIO(data)) as container:
        if container.duration and container.duration > 0:
            duration_sec = float(container.duration) / av.time_base

        if container.streams.video:
            vstream = container.streams.video[0]
            if vstream.duration and vstream.time_base:
                stream_dur = float(vstream.duration * vstream.time_base)
                if stream_dur > 0:
                    duration_sec = stream_dur

            w = getattr(vstream.codec_context, "width", None)
            h = getattr(vstream.codec_context, "height", None)
            if isinstance(w, int) and w > 0 and isinstance(h, int) and h > 0:
                width, height = w, h

            # 抽取约 0.5s~1.0s (或时长 10% 处) 的视频帧作为封面，避开片头黑场淡入帧
            target_sec = (
                min(1.0, max(0.5, duration_sec * 0.1))
                if duration_sec and duration_sec > 0.5
                else 0.0
            )
            target_frame = None
            for idx, frame in enumerate(container.decode(vstream)):
                target_frame = frame
                if frame.width > 0 and frame.height > 0:
                    width, height = frame.width, frame.height
                pts_sec = (
                    float(frame.pts * vstream.time_base)
                    if frame.pts is not None and vstream.time_base
                    else (idx / 30.0)
                )
                if pts_sec >= target_sec or idx >= 30:
                    break

            if target_frame is not None:
                jpeg_bytes = _encode_video_frame_to_jpeg(target_frame)
                if jpeg_bytes:
                    cover_bytes = jpeg_bytes
                    cover_mime = "image/jpeg"

    # 2. 通过 mutagen 补充读取时长与 MP4 内嵌封面标签 (covr)
    if duration_sec is None or cover_bytes is None:
        with contextlib.suppress(Exception):
            media = mutagen.File(io.BytesIO(data), filename=file_name or None)
            info = getattr(media, "info", None)
            if (duration_sec is None or duration_sec <= 0) and info is not None:
                length = getattr(info, "length", 0.0)
                if isinstance(length, (int, float)) and length > 0:
                    duration_sec = float(length)

            if cover_bytes is None:
                tags = getattr(media, "tags", None)
                if tags and "covr" in tags and tags["covr"]:
                    covr_item = tags["covr"][0]
                    raw_covr = bytes(covr_item)
                    if raw_covr:
                        cover_bytes = raw_covr
                        cover_mime = _detect_magic_mime(raw_covr) or "image/jpeg"

    # 3. 通过纯 Python MP4 Box 解析器补充时长与视频轨道分辨率
    if duration_sec is None or width is None or height is None:
        box_dur, box_w, box_h = _parse_mp4_boxes(data)
        if (
            (duration_sec is None or duration_sec <= 0)
            and box_dur is not None
            and box_dur > 0
        ):
            duration_sec = box_dur
        if (width is None or height is None) and box_w and box_h:
            width, height = box_w, box_h

    # 4. 兜底时长与默认封面图
    final_duration = (
        max(1, round(duration_sec))
        if duration_sec is not None and duration_sec > 0
        else max(1, min(600, int(len(data) / (256 * 1024)) or 5))
    )
    if not cover_bytes:
        cover_bytes = build_default_video_cover_png()
        cover_mime = "image/png"

    return {
        "duration": final_duration,
        "width": width,
        "height": height,
        "cover_bytes": cover_bytes,
        "cover_mime": cover_mime,
    }
