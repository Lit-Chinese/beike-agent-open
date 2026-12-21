"""WAV 容器的字节级封口与完整性核验。

部分流式 TTS 服务会返回可播放的 PCM 字节，但把 RIFF 和 ``data`` 长度写成
接近 2GB 的占位值。本模块只修复这种可以明确识别的流式占位头；普通长度不符、
截断或格式非法的 WAV 一律拒绝，不根据文件名或播放器的宽容行为补猜。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass


class WavIntegrityError(ValueError):
    """WAV 字节不能被可靠封口或核验。"""


@dataclass(frozen=True, slots=True)
class WavByteFacts:
    """从真实文件字节得到的 PCM WAV 事实。"""

    channels: int
    sample_width_bytes: int
    sample_rate_hz: int
    frame_count: int
    data_size_bytes: int

    @property
    def duration_seconds(self) -> float:
        return self.frame_count / self.sample_rate_hz


_STREAMING_PLACEHOLDER_MIN = 0x7FFF0000


def _u16(payload: bytes, offset: int) -> int:
    return struct.unpack_from("<H", payload, offset)[0]


def _u32(payload: bytes, offset: int) -> int:
    return struct.unpack_from("<I", payload, offset)[0]


def _inspect(
    payload: bytes,
    *,
    allow_streaming_placeholder: bool,
) -> tuple[WavByteFacts, int | None, int | None]:
    if not isinstance(payload, bytes) or len(payload) < 12:
        raise WavIntegrityError("WAV 文件过短，缺少完整的 RIFF 头。")
    if payload[:4] != b"RIFF" or payload[8:12] != b"WAVE":
        raise WavIntegrityError("文件不是有效的 RIFF/WAVE 音频。")

    riff_size = _u32(payload, 4)
    riff_is_placeholder = riff_size >= _STREAMING_PLACEHOLDER_MIN
    if not riff_is_placeholder and riff_size + 8 != len(payload):
        raise WavIntegrityError("WAV 的 RIFF 长度与实际文件字节不一致。")

    offset = 12
    fmt: tuple[int, int, int, int] | None = None
    data_size: int | None = None
    streaming_data_header: int | None = None
    while offset < len(payload):
        if offset + 8 > len(payload):
            raise WavIntegrityError("WAV 末尾存在不完整的区块头。")
        chunk_id = payload[offset : offset + 4]
        declared_size = _u32(payload, offset + 4)
        chunk_start = offset + 8
        remaining = len(payload) - chunk_start
        is_streaming_data = (
            chunk_id == b"data"
            and allow_streaming_placeholder
            and riff_is_placeholder
            and declared_size >= _STREAMING_PLACEHOLDER_MIN
            and declared_size > remaining
        )
        if declared_size > remaining and not is_streaming_data:
            raise WavIntegrityError("WAV 区块声明长度超过了实际剩余字节，文件可能已截断。")

        if is_streaming_data:
            if data_size is not None:
                raise WavIntegrityError("WAV 中存在多个音频数据区块，不能可靠封口。")
            data_size = remaining
            streaming_data_header = offset
            offset = len(payload)
            continue

        chunk_end = chunk_start + declared_size
        padded_end = chunk_end + (declared_size & 1)
        if padded_end > len(payload):
            raise WavIntegrityError("WAV 区块缺少规定的填充字节，文件可能已截断。")
        if chunk_id == b"fmt ":
            if fmt is not None:
                raise WavIntegrityError("WAV 中存在多个格式区块。")
            if declared_size < 16:
                raise WavIntegrityError("WAV 的格式区块不完整。")
            encoding = _u16(payload, chunk_start)
            channels = _u16(payload, chunk_start + 2)
            sample_rate = _u32(payload, chunk_start + 4)
            byte_rate = _u32(payload, chunk_start + 8)
            block_align = _u16(payload, chunk_start + 12)
            bits_per_sample = _u16(payload, chunk_start + 14)
            if encoding != 1:
                raise WavIntegrityError("当前只接受可核验的未压缩 PCM WAV。")
            if (
                channels <= 0
                or sample_rate <= 0
                or bits_per_sample <= 0
                or bits_per_sample % 8
            ):
                raise WavIntegrityError("WAV 的声道、采样率或采样位数无效。")
            sample_width = bits_per_sample // 8
            if block_align != channels * sample_width:
                raise WavIntegrityError("WAV 的每帧字节数与声道和采样位数不一致。")
            if byte_rate != sample_rate * block_align:
                raise WavIntegrityError("WAV 的字节率与采样参数不一致。")
            fmt = channels, sample_width, sample_rate, block_align
        elif chunk_id == b"data":
            if data_size is not None:
                raise WavIntegrityError("WAV 中存在多个音频数据区块。")
            data_size = declared_size
        offset = padded_end

    if riff_is_placeholder and streaming_data_header is None:
        raise WavIntegrityError("WAV 的 RIFF 长度仍是流式占位值，但数据区块无法可靠封口。")
    if fmt is None:
        raise WavIntegrityError("WAV 缺少格式区块。")
    if data_size is None or data_size <= 0:
        raise WavIntegrityError("WAV 没有可播放的音频数据。")
    channels, sample_width, sample_rate, block_align = fmt
    if data_size % block_align:
        raise WavIntegrityError("WAV 音频数据不是完整采样帧，文件可能已截断。")
    facts = WavByteFacts(
        channels=channels,
        sample_width_bytes=sample_width,
        sample_rate_hz=sample_rate,
        frame_count=data_size // block_align,
        data_size_bytes=data_size,
    )
    return facts, streaming_data_header, data_size


def finalize_streaming_wav(payload: bytes) -> bytes:
    """返回已按实际字节封口的 PCM WAV。

    完整 WAV 原样返回；只有 RIFF 与 ``data`` 同时使用明确的大尺寸流式占位值
    时才重写长度。其他长度不符均视为截断或非法文件。
    """

    _facts, data_header, actual_data_size = _inspect(
        payload,
        allow_streaming_placeholder=True,
    )
    if data_header is None:
        return payload
    normalized = bytearray(payload)
    if actual_data_size is None:
        raise WavIntegrityError("流式 WAV 没有可核对的真实数据长度。")
    if actual_data_size & 1:
        normalized.append(0)
    struct.pack_into("<I", normalized, 4, len(normalized) - 8)
    struct.pack_into("<I", normalized, data_header + 4, actual_data_size)
    closed = bytes(normalized)
    inspect_closed_wav(closed)
    return closed


def inspect_closed_wav(payload: bytes) -> WavByteFacts:
    """只按真实字节核验已经封口的 PCM WAV，不接受流式占位头。"""

    facts, data_header, _data_size = _inspect(
        payload,
        allow_streaming_placeholder=False,
    )
    if data_header is not None:  # pragma: no cover - 禁止占位时不会出现
        raise WavIntegrityError("WAV 仍含流式占位长度。")
    return facts


__all__ = [
    "WavByteFacts",
    "WavIntegrityError",
    "finalize_streaming_wav",
    "inspect_closed_wav",
]
