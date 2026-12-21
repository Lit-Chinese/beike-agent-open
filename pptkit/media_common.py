"""Shared, dependency-free helpers for media generation agents."""

from __future__ import annotations

import base64
import binascii
import json
import os
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from pptkit.llm import load_env_file
from pptkit.model_gateway import (
    is_sensitive_outbound_key,
    sanitize_attachment_names,
    sanitize_outbound_text,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OPENMAIC_BASE_URL = "http://127.0.0.1:3000"
DEFAULT_CONFIG_PATHS = (
    PROJECT_ROOT / ".env",
)
MAX_MEDIA_TEXT_CHARS = 20_000
MAX_MEDIA_CONTEXT_DEPTH = 8
MAX_MEDIA_CONTEXT_FIELDS = 256
MAX_MEDIA_CONTEXT_ITEMS = 200
MAX_INLINE_IMAGE_BYTES = 10 * 1024 * 1024
_INLINE_IMAGE_MIME_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "image/bmp",
        "image/tiff",
    }
)
_ATTACHMENT_KEYS = frozenset(
    {
        "attachment",
        "attachments",
        "attachment_name",
        "attachment_names",
        "file",
        "files",
        "filename",
        "filenames",
        "upload",
        "uploads",
    }
)


class MediaGenerationError(RuntimeError):
    """Raised when a provider cannot produce a verifiable media file."""


@dataclass(frozen=True)
class OpenMAICConfig:
    base_url: str
    api_key: str = ""
    timeout: float = 120.0


class MediaTransport(Protocol):
    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        timeout: float,
    ) -> dict[str, Any]: ...

    def download(
        self,
        url: str,
        *,
        timeout: float,
        max_bytes: int,
    ) -> tuple[bytes, str]: ...


def configuration_values(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Load media settings without ever returning them from public status APIs."""

    paths = (Path(env_path),) if env_path is not None else DEFAULT_CONFIG_PATHS
    values: dict[str, str] = {}
    for path in paths:
        if path.exists():
            values.update(load_env_file(path))
    values.update(dict(os.environ if environ is None else environ))
    return values


def first_value(values: Mapping[str, str], *names: str) -> str:
    for name in names:
        value = str(values.get(name) or "").strip()
        if value:
            return value
    return ""


def load_openmaic_config(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> OpenMAICConfig | None:
    values = configuration_values(env_path, environ=environ)
    base_url = (
        first_value(values, "OPENMAIC_BASE_URL", "OPENMAIC_URL", "MAIC_URL")
        or DEFAULT_OPENMAIC_BASE_URL
    )
    timeout_raw = first_value(values, "OPENMAIC_TIMEOUT", "MEDIA_TIMEOUT")
    try:
        timeout = float(timeout_raw) if timeout_raw else 120.0
    except ValueError:
        timeout = 120.0
    return OpenMAICConfig(
        base_url=base_url.rstrip("/"),
        api_key=first_value(values, "OPENMAIC_API_KEY", "MAIC_API_KEY"),
        timeout=timeout,
    )


def openmaic_capability(
    config: OpenMAICConfig,
    transport: MediaTransport,
    capability: str,
) -> bool:
    try:
        body, _ = transport.download(
            f"{config.base_url}/api/health",
            timeout=min(config.timeout, 15.0),
            max_bytes=1024 * 1024,
        )
        data = json.loads(body.decode("utf-8"))
    except Exception:
        return False
    if not isinstance(data, dict) or data.get("success") is not True:
        return False
    nested = data.get("data") if isinstance(data.get("data"), dict) else data
    capabilities = nested.get("capabilities") if isinstance(nested, dict) else None
    return isinstance(capabilities, dict) and capabilities.get(capability) is True


def sanitize_media_text(
    value: Any,
    *,
    max_chars: int = MAX_MEDIA_TEXT_CHARS,
) -> str:
    """清理即将发往外部模型或媒体服务的教师可控文字。"""

    return sanitize_outbound_text(value, max_length=max(0, int(max_chars)))


def sanitize_media_attachment_names(
    values: list[str] | tuple[str, ...],
    *,
    max_items: int = 20,
) -> list[str]:
    """附件只保留安全 basename，不把服务器目录发给外部服务。"""

    return sanitize_attachment_names(values, max_items=max_items)


def _validated_inline_image_data_uri(value: str) -> str | None:
    """只允许图片模型官方支持且不超过 10MB 的内联图片。"""

    header, separator, encoded = str(value or "").partition(",")
    if not separator or not header.startswith("data:") or not header.endswith(";base64"):
        return None
    mime_type = header[5:-7].casefold()
    if mime_type not in _INLINE_IMAGE_MIME_TYPES:
        return None
    if len(encoded) > ((MAX_INLINE_IMAGE_BYTES + 2) // 3) * 4 + 8:
        return None
    try:
        decoded = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        return None
    if not decoded or len(decoded) > MAX_INLINE_IMAGE_BYTES:
        return None
    return value


def _sanitize_media_value(
    value: Any,
    *,
    depth: int = 0,
    max_string: int = 12_000,
    field_name: str = "",
) -> Any:
    if depth > MAX_MEDIA_CONTEXT_DEPTH:
        return None
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for raw_key, raw_value in list(value.items())[: MAX_MEDIA_CONTEXT_FIELDS * 2]:
            key = str(raw_key or "").strip()
            if not key or is_sensitive_outbound_key(key):
                continue
            if key.casefold() in _ATTACHMENT_KEYS:
                raw_items = (
                    list(raw_value)
                    if isinstance(raw_value, (list, tuple))
                    else [raw_value]
                )
                safe_names = sanitize_media_attachment_names(
                    [str(item or "") for item in raw_items],
                    max_items=20,
                )
                sanitized = safe_names if isinstance(raw_value, (list, tuple)) else (
                    safe_names[0] if safe_names else None
                )
            else:
                sanitized = _sanitize_media_value(
                    raw_value,
                    depth=depth + 1,
                    max_string=max_string,
                    field_name=key,
                )
            if sanitized is not None:
                result[key] = sanitized
            if len(result) >= MAX_MEDIA_CONTEXT_FIELDS:
                break
        return result or None
    if isinstance(value, (list, tuple)):
        return [
            sanitized
            for item in value[:MAX_MEDIA_CONTEXT_ITEMS]
            if (
                sanitized := _sanitize_media_value(
                    item,
                    depth=depth + 1,
                    max_string=max_string,
                    field_name=field_name,
                )
            )
            is not None
        ]
    if isinstance(value, str):
        if field_name.casefold() == "image":
            inline_image = _validated_inline_image_data_uri(value)
            if inline_image is not None:
                return inline_image
        return sanitize_media_text(value, max_chars=max_string) or None
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if value == value and value not in {float("inf"), float("-inf")} else None
    return None


def sanitize_media_payload(value: Any) -> Any:
    """递归清理媒体服务 JSON，作为具体智能体之外的最后一道防线。"""

    return _sanitize_media_value(value, max_string=12_000)


def serialize_context(value: Any, *, max_chars: int = 12_000) -> str:
    if value is None:
        return ""
    safe_value = sanitize_media_payload(value)
    if isinstance(safe_value, str):
        text = safe_value
    else:
        text = json.dumps(
            safe_value if safe_value is not None else {},
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
    text = text.strip()
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n（材料过长，已截取前部供本轮生成）"


def next_version_path(output_dir: str | Path, stem: str, version: int, suffix: str) -> Path:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    candidate_version = max(1, int(version))
    while True:
        candidate = directory / f"{stem}-v{candidate_version:03d}{suffix}"
        if not candidate.exists():
            return candidate
        candidate_version += 1


def atomic_write(path: str | Path, data: bytes) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_bytes(data)
    temporary.replace(target)
    return target


def image_format(data: bytes) -> tuple[str, int | None, int | None]:
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        return "png", int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", None, None
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif", None, None
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", None, None
    raise MediaGenerationError("图片服务没有返回可识别的 PNG、JPEG、GIF 或 WebP 文件。")


def audio_format(data: bytes) -> str:
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if len(data) >= 12 and data[:4] == b"FORM" and data[8:12] in {b"AIFF", b"AIFC"}:
        return "aiff"
    if data.startswith(b"ID3") or (len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "mp3"
    if data.startswith(b"OggS"):
        return "ogg"
    if data.startswith(b"fLaC"):
        return "flac"
    raise MediaGenerationError("语音服务没有返回可识别的 WAV、AIFF、MP3、Ogg 或 FLAC 文件。")


def _validate_url(url: str) -> str:
    parsed = urllib_parse.urlparse(url)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise MediaGenerationError("媒体服务返回了不安全或无效的下载地址。")
    http_allowed = (
        parsed.hostname in {"127.0.0.1", "localhost", "::1", "aliyuncs.com"}
        or parsed.hostname.endswith(".aliyuncs.com")
    )
    if parsed.scheme == "http" and not http_allowed:
        raise MediaGenerationError("媒体下载地址必须使用 HTTPS。")
    return url


@dataclass(frozen=True)
class UrllibMediaTransport:
    retries: int = 2
    # 需要鉴权头的图库（如 Pexels 的 Authorization）用它注入；默认为空，
    # 既有调用方行为不变。
    extra_headers: tuple[tuple[str, str], ...] = ()

    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        safe_payload = sanitize_media_payload(payload)
        if not isinstance(safe_payload, Mapping):
            raise MediaGenerationError("媒体服务请求内容格式不正确。")
        request = urllib_request.Request(
            _validate_url(url),
            data=json.dumps(
                safe_payload,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8"),
            headers=dict(headers),
            method="POST",
        )
        for attempt in range(self.retries + 1):
            try:
                with urllib_request.urlopen(request, timeout=timeout) as response:
                    body = response.read(4 * 1024 * 1024 + 1)
                    if len(body) > 4 * 1024 * 1024:
                        raise MediaGenerationError("媒体服务返回的 JSON 过大，已停止处理。")
                    parsed = json.loads(body.decode("utf-8"))
                    if not isinstance(parsed, dict):
                        raise MediaGenerationError("媒体服务返回的数据结构不正确。")
                    return parsed
            except urllib_error.HTTPError as exc:
                if exc.code == 429 and attempt < self.retries:
                    time.sleep(min(2 ** (attempt + 1), 8))
                    continue
                detail = sanitize_media_text(
                    exc.read().decode("utf-8", errors="ignore"),
                    max_chars=300,
                )
                raise MediaGenerationError(f"媒体服务拒绝了请求（{exc.code}）：{detail}") from exc
            except (TimeoutError, socket.timeout) as exc:
                if attempt < self.retries:
                    time.sleep(min(2 ** (attempt + 1), 8))
                    continue
                raise MediaGenerationError("媒体服务连续超时，请稍后重试。") from exc
            except urllib_error.URLError as exc:
                raise MediaGenerationError("无法连接媒体服务，请稍后重试。") from exc
            except json.JSONDecodeError as exc:
                raise MediaGenerationError("媒体服务返回的不是有效 JSON。") from exc
        raise MediaGenerationError("媒体服务本轮没有完成请求。")

    def download(
        self,
        url: str,
        *,
        timeout: float,
        max_bytes: int,
    ) -> tuple[bytes, str]:
        request = urllib_request.Request(
            _validate_url(url),
            headers={"User-Agent": "BeikeMedia/1.0", **dict(self.extra_headers)},
        )
        try:
            with urllib_request.urlopen(request, timeout=timeout) as response:
                declared = int(response.headers.get("Content-Length") or 0)
                if declared > max_bytes:
                    raise MediaGenerationError("媒体文件超过系统允许的大小。")
                data = response.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise MediaGenerationError("媒体文件超过系统允许的大小。")
                return data, str(response.headers.get("Content-Type") or "")
        except urllib_error.HTTPError as exc:
            raise MediaGenerationError(f"下载媒体文件失败（{exc.code}）。") from exc
        except urllib_error.URLError as exc:
            raise MediaGenerationError(f"无法下载媒体文件：{exc.reason}") from exc
