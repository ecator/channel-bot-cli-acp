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
    extract_audio_duration_ms,
    extract_video_metadata,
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


def test_extract_audio_and_video_metadata_pure_python() -> None:
    import io
    import struct
    import wave

    # 1. 纯 Python 解析 2.5 秒 WAV 音频时长 (2500 ms)
    wav_buf = io.BytesIO()
    with wave.open(wav_buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * 20000)  # 20000 / 8000 = 2.5s
    assert extract_audio_duration_ms(wav_buf.getvalue(), "test.wav") == 2500

    # 2. 纯 Python 解析 60 帧 AMR-NB 语音时长 (60 * 20ms = 1200 ms)
    amr_frame = bytes([0x04]) + b"\x00" * 12  # ft=0 -> 13 bytes per frame
    amr_bytes = b"#!AMR\n" + amr_frame * 60
    assert extract_audio_duration_ms(amr_bytes, "voice.amr") == 1200

    # 3. 纯 Python 解析 MP4 (moov -> mvhd & tkhd) 视频时长(12s)与分辨率(1280x720)
    mvhd_payload = (
        struct.pack(">B3sII", 0, b"\x00\x00\x00", 0, 0)
        + struct.pack(">II", 1000, 12000)
        + b"\x00" * 80
    )
    mvhd_box = struct.pack(">I4s", 8 + len(mvhd_payload), b"mvhd") + mvhd_payload

    tkhd_payload = b"\x00" * 76 + struct.pack(">II", 1280 << 16, 720 << 16)
    tkhd_box = struct.pack(">I4s", 8 + len(tkhd_payload), b"tkhd") + tkhd_payload
    trak_box = struct.pack(">I4s", 8 + len(tkhd_box), b"trak") + tkhd_box

    moov_payload = mvhd_box + trak_box
    moov_box = struct.pack(">I4s", 8 + len(moov_payload), b"moov") + moov_payload
    mp4_bytes = b"\x00\x00\x00\x14ftypisom\x00\x00\x02\x00isom" + moov_box

    meta = extract_video_metadata(mp4_bytes, "demo.mp4")
    assert meta["duration"] == 12
    assert meta["width"] == 1280
    assert meta["height"] == 720
    assert meta["cover_bytes"].startswith(b"\x89PNG\r\n\x1a\n")
    assert meta["cover_mime"] == "image/png"

    # 4. 使用 PyAV 内存合成真实 H.264 MP4 视频，验证真实视频帧 JPEG 封面抽取与分辨率解析
    import av

    real_mp4_buf = io.BytesIO()
    with av.open(real_mp4_buf, mode="w", format="mp4") as out_container:
        vstream = out_container.add_stream("libx264", rate=10)
        vstream.width = 320
        vstream.height = 180
        vstream.pix_fmt = "yuv420p"
        for _ in range(20):  # 2 秒视频
            frame = av.VideoFrame(320, 180, "rgb24")
            for pkt in vstream.encode(frame.reformat(format="yuv420p")):
                out_container.mux(pkt)
        for pkt in vstream.encode(None):
            out_container.mux(pkt)

    real_meta = extract_video_metadata(real_mp4_buf.getvalue(), "real.mp4")
    assert real_meta["duration"] == 2
    assert real_meta["width"] == 320
    assert real_meta["height"] == 180
    assert real_meta["cover_mime"] == "image/jpeg"
    assert real_meta["cover_bytes"].startswith(b"\xff\xd8\xff")
