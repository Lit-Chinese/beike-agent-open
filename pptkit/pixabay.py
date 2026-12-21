"""Pixabay 免费图片库适配器。

官方 API（https://pixabay.com/api/docs/）支持中文检索（lang=zh）、
图片类型与安全搜索过滤。从大陆访问 API 与图片 CDN 均可达
——这是主链三源里 Wikimedia 整域不可达
之后，实景照片检索的第一替补。

条款合规（接入时逐条核对）：
- 选中的图片必须下载到自己的服务器，不允许永久盗链——本适配器
  命中即下载落盘，作品引用本地文件；
- API 结果要求缓存、默认限速——本产品是教师逐轮触发的低频调用，
  每轮最多一次检索请求，不做批量抓取；
- 无密钥时静默停用，不影响其余图库。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from urllib import parse as urllib_parse

from pptkit.media_common import (
    MediaGenerationError,
    MediaTransport,
    UrllibMediaTransport,
    atomic_write,
    configuration_values,
    first_value,
    image_format,
    next_version_path,
    sanitize_media_text,
)

DEFAULT_API_URL = "https://pixabay.com/api/"
LICENSE = "Pixabay Content License"
ATTRIBUTION = "Pixabay (pixabay.com) · Pixabay Content License"
PPT_ATTRIBUTION_PREFIX = "照片：Pixabay"


@dataclass(frozen=True)
class PixabayConfig:
    enabled: bool = True
    api_key: str = ""
    timeout: float = 10.0
    api_url: str = DEFAULT_API_URL


@dataclass(frozen=True)
class PixabayAsset:
    path: Path
    tags: str
    author: str
    source_url: str
    image_url: str
    width: int
    height: int

    @property
    def model(self) -> str:
        return "pixabay-photo-library"

    @property
    def ppt_attribution(self) -> str:
        return f"{PPT_ATTRIBUTION_PREFIX} · {self.author} · {LICENSE}"


def _as_bool(value: str, *, default: bool) -> bool:
    normalized = str(value or "").strip().casefold()
    if not normalized:
        return default
    return normalized not in {"0", "false", "off", "no"}


def load_pixabay_config(
    env_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> PixabayConfig:
    values = configuration_values(env_path, environ=environ)
    timeout_raw = first_value(values, "PIXABAY_TIMEOUT")
    try:
        timeout = float(timeout_raw) if timeout_raw else 10.0
    except ValueError:
        timeout = 10.0
    return PixabayConfig(
        enabled=_as_bool(str(values.get("PIXABAY_ENABLED") or ""), default=True),
        api_key=(first_value(values, "PIXABAY_API_KEY") or "").strip(),
        timeout=max(1.0, min(timeout, 30.0)),
        api_url=(first_value(values, "PIXABAY_API_URL") or DEFAULT_API_URL),
    )


def _contains_cjk(value: str) -> bool:
    return any("㐀" <= char <= "鿿" for char in value)


def _safe_hit(hit: Mapping[str, Any], *, minimum_width: int) -> dict[str, Any] | None:
    if str(hit.get("type") or "").casefold() not in {"photo", "illustration"}:
        return None
    image_url = str(hit.get("largeImageURL") or hit.get("webformatURL") or "").strip()
    source_url = str(hit.get("pageURL") or "").strip()
    if not image_url or not source_url:
        return None
    width = int(hit.get("imageWidth") or 0)
    height = int(hit.get("imageHeight") or 0)
    if width < minimum_width or height <= 0:
        return None
    return {
        "tags": str(hit.get("tags") or "").strip(),
        "author": str(hit.get("user") or "Pixabay").strip() or "Pixabay",
        "source_url": source_url,
        "image_url": image_url,
        "width": width,
        "height": height,
    }


def search_images(
    query: str,
    *,
    min_width: int = 800,
    config: PixabayConfig | None = None,
    transport: MediaTransport | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    cfg = config or load_pixabay_config()
    if not cfg.enabled or not cfg.api_key:
        return []
    safe_query = sanitize_media_text(query, max_chars=100).strip()
    if not safe_query:
        return []
    params = {
        "key": cfg.api_key,
        "q": safe_query,
        "image_type": "photo",
        "safesearch": "true",
        "per_page": str(max(3, min(int(limit), 20))),
        "min_width": str(max(1, int(min_width))),
    }
    if _contains_cjk(safe_query):
        params["lang"] = "zh"
    url = f"{cfg.api_url}?{urllib_parse.urlencode(params)}"
    client = transport or UrllibMediaTransport(retries=0)
    body, _ = client.download(url, timeout=cfg.timeout, max_bytes=4 * 1024 * 1024)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MediaGenerationError("Pixabay 返回的检索结果无法读取。") from exc
    hits = payload.get("hits") if isinstance(payload, Mapping) else None
    if not isinstance(hits, list):
        raise MediaGenerationError("Pixabay 返回的检索结构不正确。")
    return [
        accepted
        for hit in hits
        if isinstance(hit, Mapping)
        and (accepted := _safe_hit(hit, minimum_width=max(1, int(min_width))))
        is not None
    ]


def retrieve_image(
    query: str,
    *,
    output_dir: str | Path,
    version: int,
    min_width: int = 800,
    config: PixabayConfig | None = None,
    transport: MediaTransport | None = None,
) -> PixabayAsset | None:
    cfg = config or load_pixabay_config()
    if not cfg.enabled or not cfg.api_key:
        return None
    client = transport or UrllibMediaTransport(retries=0)
    matches = search_images(
        query,
        min_width=min_width,
        config=cfg,
        transport=client,
        limit=8,
    )
    if not matches:
        return None
    best = matches[0]
    data, _ = client.download(
        str(best["image_url"]),
        timeout=cfg.timeout,
        max_bytes=25 * 1024 * 1024,
    )
    suffix, decoded_width, decoded_height = image_format(data)
    width = int(decoded_width or best["width"])
    height = int(decoded_height or best["height"])
    target = next_version_path(output_dir, "teaching-image", version, f".{suffix}")
    atomic_write(target, data)
    return PixabayAsset(
        path=target,
        tags=str(best["tags"]),
        author=str(best["author"]),
        source_url=str(best["source_url"]),
        image_url=str(best["image_url"]),
        width=width,
        height=height,
    )


__all__ = [
    "ATTRIBUTION",
    "DEFAULT_API_URL",
    "LICENSE",
    "PPT_ATTRIBUTION_PREFIX",
    "PixabayAsset",
    "PixabayConfig",
    "load_pixabay_config",
    "retrieve_image",
    "search_images",
]
