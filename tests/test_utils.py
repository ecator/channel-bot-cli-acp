"""多模态转换与工具函数单元测试。"""

from __future__ import annotations

import base64

from acp.schema import (
    AudioContentBlock,
    BlobResourceContents,
    EmbeddedResourceContentBlock,
    ImageContentBlock,
    TextContentBlock,
    TextResourceContents,
)

from channel_bot_cli_acp.utils import (
    create_media_from_bytes,
    format_iso_time,
    guess_mime_type,
    normalize_prompt_blocks,
)


def test_format_iso_time() -> None:
    assert format_iso_time(None) == ""
    assert format_iso_time("") == ""
    # 秒级与毫秒级时间戳均可格式化为包含 T 的 ISO 时间
    sec_iso = format_iso_time(1700000000)
    ms_iso = format_iso_time(1700000000000)
    assert "T" in sec_iso
    assert sec_iso == ms_iso
    assert format_iso_time("not-a-ts") == "not-a-ts"


def test_guess_mime_type() -> None:
    assert guess_mime_type("data.json") == "application/json"
    assert guess_mime_type("report.csv") == "text/csv"
    assert guess_mime_type("doc.pdf") == "application/pdf"
    assert guess_mime_type("script.py") == "text/plain"
    assert guess_mime_type(None, "image") == "image/png"
    assert guess_mime_type(None, "audio") == "audio/mp3"
    assert guess_mime_type(None, "video") == "video/mp4"
    assert guess_mime_type("archive.bin", "file") == "application/octet-stream"


def test_create_media_from_bytes_image_and_audio() -> None:
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    block = create_media_from_bytes(
        png_bytes, file_name="chart.png", resource_type="image"
    )
    assert isinstance(block, ImageContentBlock)
    assert block.mime_type == "image/png"
    assert base64.b64decode(block.data) == png_bytes
    assert block.uri == "attachment:///chart.png"

    # Magic bytes 兜底识别无文件名 PNG
    magic_block = create_media_from_bytes(
        png_bytes, file_name=None, resource_type="file"
    )
    assert isinstance(magic_block, ImageContentBlock)
    assert magic_block.mime_type == "image/png"

    # 音频转换
    audio_bytes = b"ID3-fake-mp3-bytes"
    audio_block = create_media_from_bytes(
        audio_bytes, file_name="voice.mp3", resource_type="audio"
    )
    assert isinstance(audio_block, AudioContentBlock)
    assert audio_block.mime_type in ("audio/mpeg", "audio/mp3")
    assert base64.b64decode(audio_block.data) == audio_bytes


def test_create_media_from_bytes_text_pdf_and_fallback() -> None:
    # 文本/代码文件 -> EmbeddedResourceContentBlock(TextResourceContents)
    py_bytes = "print('你好 ACP')\n".encode()
    py_block = create_media_from_bytes(
        py_bytes, file_name="hello.py", resource_type="file"
    )
    assert isinstance(py_block, EmbeddedResourceContentBlock)
    assert isinstance(py_block.resource, TextResourceContents)
    assert py_block.resource.text == "print('你好 ACP')\n"
    assert py_block.resource.uri == "attachment:///hello.py"

    # PDF 文件 -> EmbeddedResourceContentBlock(BlobResourceContents)
    pdf_bytes = b"%PDF-1.7 fake pdf content"
    pdf_block = create_media_from_bytes(
        pdf_bytes, file_name="spec.pdf", resource_type="file"
    )
    assert isinstance(pdf_block, EmbeddedResourceContentBlock)
    assert isinstance(pdf_block.resource, BlobResourceContents)
    assert pdf_block.resource.mime_type == "application/pdf"
    assert base64.b64decode(pdf_block.resource.blob) == pdf_bytes

    # 不可解码二进制文件 -> 降级为描述性 TextContentBlock
    bin_bytes = b"\x80\x81\xfe\xff\x00\x01"
    bin_block = create_media_from_bytes(
        bin_bytes, file_name="archive.bin", resource_type="file"
    )
    assert isinstance(bin_block, TextContentBlock)
    assert "archive.bin" in bin_block.text


def test_normalize_prompt_blocks() -> None:
    img = ImageContentBlock(data="AAAA", mime_type="image/png")
    blocks = normalize_prompt_blocks(["---\nchannel: feishu\n---\n", "你好", img])
    assert len(blocks) == 3
    assert isinstance(blocks[0], TextContentBlock)
    assert isinstance(blocks[1], TextContentBlock)
    assert blocks[1].text == "你好"
    assert blocks[2] is img
